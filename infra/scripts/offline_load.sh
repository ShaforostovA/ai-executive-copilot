#!/usr/bin/env bash
set -euo pipefail

VERSION=${1:?Usage: offline_load.sh <version> [--verify-import]}
case "$VERSION" in
  *[!A-Za-z0-9._-]*) echo "Unsafe release version" >&2; exit 1;;
esac
case "${2:-}" in
  "") cd /tmp;;
  --verify-import) ;; # Load from the current directory without installing the application.
  *) echo "Unknown import mode" >&2; exit 1;;
esac
MANIFEST="copilot-release-${VERSION}.manifest.json"
for file in "$MANIFEST" "copilot-images-${VERSION}.tar" "copilot-release-${VERSION}.tar.gz"; do
  read -r digest target < "$file.sha256"
  [[ "${target#\*}" == "$file" ]] || { echo "Unexpected checksum target" >&2; exit 1; }
  printf '%s *%s\n' "$digest" "$file" | sha256sum -c -
done

tar -xOzf "copilot-release-${VERSION}.tar.gz" ./release-manifest.json | cmp - "$MANIFEST"
"${PYTHON:-python3}" - "$MANIFEST" "$VERSION" <<'PY'
import json
import subprocess
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
archive = f"copilot-images-{sys.argv[2]}.tar"
checksum = Path(archive + ".sha256").read_text().split()[0]
if manifest["version"] != sys.argv[2] or manifest["platform"] != "linux/amd64":
    raise SystemExit("Incorrect release version or platform")
if manifest["images_archive"] != {"name": archive, "sha256": checksum}:
    raise SystemExit("Image archive does not match release manifest")
expected_names = {"postgres:17-alpine", "caddy:2-alpine", "qdrant/qdrant:v1.20.2"}
expected_names.update(
    f"copilot-{service}:{sys.argv[2]}"
    for service in ("api", "frontend", "transcription-worker", "transcription-local")
)
if set(manifest["images"]) != expected_names:
    raise SystemExit("Unexpected release images")
subprocess.run(["docker", "load", "-i", archive], check=True)
for name, expected in manifest["images"].items():
    actual = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", name],
        text=True,
    ).strip()
    if actual != expected + " linux/amd64":
        raise SystemExit(f"Image mismatch: {name}")
api_image = manifest["images"][f"copilot-api:{sys.argv[2]}"]
head = subprocess.check_output(
    ["docker", "run", "--rm", "--network", "none", "--pull=never", "--read-only",
     "--entrypoint", "python", api_image, "-c",
     "from alembic.script import ScriptDirectory; head, = ScriptDirectory('/app/backend/alembic').get_heads(); print(head)"],
    text=True,
).strip()
if not head or head != manifest["alembic_head"]:
    raise SystemExit("Packaged API migrations do not match manifest")
print("Verified Alembic head", head)
print("Verified seven linux/amd64 images for", manifest["commit"])
PY
if [[ "${2:-}" == --verify-import ]]; then exit 0; fi

install -m 755 -d /opt/copilot-staging/app /opt/copilot-staging/images
install -m 700 -d /etc/copilot-staging /var/backups/copilot-staging
tar -xzf "/tmp/copilot-release-${VERSION}.tar.gz" -C /opt/copilot-staging/app
install -m 644 "/tmp/copilot-images-${VERSION}.tar" "/opt/copilot-staging/images/copilot-images-${VERSION}.tar"
install -m 644 "/tmp/copilot-images-${VERSION}.tar.sha256" "/opt/copilot-staging/images/copilot-images-${VERSION}.tar.sha256"
printf 'Offline images and release files are ready: %s\n' "$VERSION"
