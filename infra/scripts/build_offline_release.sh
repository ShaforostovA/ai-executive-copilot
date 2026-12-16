#!/usr/bin/env bash
set -euo pipefail

VERSION=${1:?Usage: build_offline_release.sh 0.1.0-rc3 [output-directory]}
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
OUTPUT_DIRECTORY=${2:-"$ROOT/.release-smoke"}
PYTHON=${PYTHON:-python3}
cd "$ROOT"
case "$VERSION" in
  *[!A-Za-z0-9._-]*) echo "Unsafe release version" >&2; exit 1;;
esac
if [[ -n $(git status --porcelain) ]]; then
  echo "Release build requires a clean committed worktree" >&2
  exit 1
fi
COMMIT=$(git rev-parse HEAD)
mkdir -p "$OUTPUT_DIRECTORY"
API_IMAGE="copilot-api:${VERSION}"
FRONTEND_IMAGE="copilot-frontend:${VERSION}"
WORKER_IMAGE="copilot-transcription-worker:${VERSION}"
LOCAL_WORKER_IMAGE="copilot-transcription-local:${VERSION}"
IMAGES_ARCHIVE="copilot-images-${VERSION}.tar"
RELEASE_ARCHIVE="copilot-release-${VERSION}.tar.gz"
MANIFEST="copilot-release-${VERSION}.manifest.json"

docker build --platform linux/amd64 --pull=false --file backend/Dockerfile --tag "$API_IMAGE" .
docker build --platform linux/amd64 --pull=false --file frontend/Dockerfile --tag "$FRONTEND_IMAGE" .
docker build --platform linux/amd64 --pull=false --file backend/Dockerfile.transcription-worker \
  --build-arg "BASE_IMAGE=$API_IMAGE" --tag "$WORKER_IMAGE" .
docker build --platform linux/amd64 --pull=false --file backend/Dockerfile.transcription-local \
  --build-arg "WORKER_IMAGE=$WORKER_IMAGE" --tag "$LOCAL_WORKER_IMAGE" .
for image in postgres:17-alpine caddy:2-alpine qdrant/qdrant:v1.20.2; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    docker pull --platform linux/amd64 "$image"
  fi
done
for image in "$API_IMAGE" "$FRONTEND_IMAGE" "$WORKER_IMAGE" "$LOCAL_WORKER_IMAGE" postgres:17-alpine caddy:2-alpine qdrant/qdrant:v1.20.2; do
  architecture=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image")
  test "$architecture" = linux/amd64
  printf '%s %s %s\n' "$image" "$architecture" "$(docker image inspect --format '{{.Id}}' "$image")"
done

docker save --output "$OUTPUT_DIRECTORY/$IMAGES_ARCHIVE" \
  "$API_IMAGE" "$FRONTEND_IMAGE" "$WORKER_IMAGE" "$LOCAL_WORKER_IMAGE" \
  postgres:17-alpine caddy:2-alpine qdrant/qdrant:v1.20.2
(
  cd "$OUTPUT_DIRECTORY"
  sha256sum "$IMAGES_ARCHIVE" > "$IMAGES_ARCHIVE.sha256"
)
IMAGES_SHA256=$(sha256sum "$OUTPUT_DIRECTORY/$IMAGES_ARCHIVE" | awk '{print $1}')
API_ID=$(docker image inspect --format '{{.Id}}' "$API_IMAGE")
FRONTEND_ID=$(docker image inspect --format '{{.Id}}' "$FRONTEND_IMAGE")
POSTGRES_ID=$(docker image inspect --format '{{.Id}}' postgres:17-alpine)
CADDY_ID=$(docker image inspect --format '{{.Id}}' caddy:2-alpine)
WORKER_ID=$(docker image inspect --format '{{.Id}}' "$WORKER_IMAGE")
LOCAL_WORKER_ID=$(docker image inspect --format '{{.Id}}' "$LOCAL_WORKER_IMAGE")
QDRANT_ID=$(docker image inspect --format '{{.Id}}' qdrant/qdrant:v1.20.2)
ALEMBIC_HEAD=$("$PYTHON" -c "from alembic.script import ScriptDirectory; head, = ScriptDirectory('backend/alembic').get_heads(); print(head)")
if git diff --quiet v0.1.0-rc2..HEAD -- backend/alembic; then
  MIGRATIONS_CHANGED=false
else
  MIGRATIONS_CHANGED=true
fi
"$PYTHON" - "$OUTPUT_DIRECTORY/$MANIFEST" "$VERSION" "$COMMIT" "$IMAGES_SHA256" \
  "$API_ID" "$FRONTEND_ID" "$POSTGRES_ID" "$CADDY_ID" "$MIGRATIONS_CHANGED" \
  "$WORKER_ID" "$LOCAL_WORKER_ID" "$QDRANT_ID" "$ALEMBIC_HEAD" <<'PY'
import json
import sys
from pathlib import Path

(
    destination,
    version,
    commit,
    images_sha256,
    api_id,
    frontend_id,
    postgres_id,
    caddy_id,
    migrations_changed,
    worker_id,
    local_worker_id,
    qdrant_id,
    alembic_head,
) = sys.argv[1:]
manifest = {
    "version": version,
    "commit": commit,
    "platform": "linux/amd64",
    "release_tag_created": False,
    "images_archive": {
        "name": f"copilot-images-{version}.tar",
        "sha256": images_sha256,
    },
    "images": {
        f"copilot-api:{version}": api_id,
        f"copilot-frontend:{version}": frontend_id,
        "postgres:17-alpine": postgres_id,
        "caddy:2-alpine": caddy_id,
        f"copilot-transcription-worker:{version}": worker_id,
        f"copilot-transcription-local:{version}": local_worker_id,
        "qdrant/qdrant:v1.20.2": qdrant_id,
    },
    "alembic_head": alembic_head,
    "model_weights_included": False,
    "database_migrations_changed_since_rc2": migrations_changed == "true",
    "production_auto_sync_enabled": False,
    "tls_certificate_validation": True,
}
Path(destination).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
PY

TEMP_DIRECTORY=$(mktemp -d)
trap 'rm -rf "$TEMP_DIRECTORY"' EXIT
mkdir "$TEMP_DIRECTORY/release"
git archive --format=tar --output "$TEMP_DIRECTORY/source.tar" HEAD
tar -xf "$TEMP_DIRECTORY/source.tar" -C "$TEMP_DIRECTORY/release"
cp "$OUTPUT_DIRECTORY/$MANIFEST" "$TEMP_DIRECTORY/release/release-manifest.json"
tar -czf "$OUTPUT_DIRECTORY/$RELEASE_ARCHIVE" -C "$TEMP_DIRECTORY/release" .
(
  cd "$OUTPUT_DIRECTORY"
  sha256sum "$RELEASE_ARCHIVE" > "$RELEASE_ARCHIVE.sha256"
  sha256sum "$MANIFEST" > "$MANIFEST.sha256"
)
"$PYTHON" - "$OUTPUT_DIRECTORY/$RELEASE_ARCHIVE" "$OUTPUT_DIRECTORY/$MANIFEST" "$COMMIT" <<'PY'
import json
import sys
import tarfile
from pathlib import Path

archive, manifest, commit = sys.argv[1:]
forbidden = {".git", ".venv", "node_modules", "test-results", ".release-smoke", ".live-acceptance", ".local-demo"}
with tarfile.open(archive, "r:gz") as release:
    for member in release.getmembers():
        path = Path(member.name)
        if (path.name.startswith(".env") and path.name != ".env.example") or forbidden.intersection(path.parts):
            raise SystemExit(f"Forbidden release archive entry: {member.name}")
loaded = json.loads(Path(manifest).read_text(encoding="utf-8"))
assert loaded["commit"] == commit
assert loaded["release_tag_created"] is False
assert loaded["production_auto_sync_enabled"] is False
print("RELEASE_ARCHIVE_CONTENT_PASS")
PY
"$PYTHON" - "$OUTPUT_DIRECTORY" "$IMAGES_ARCHIVE" "$RELEASE_ARCHIVE" "$MANIFEST" <<'PY'
import json
import sys
from pathlib import Path

directory = Path(sys.argv[1])
result = {}
for name in sys.argv[2:]:
    path = directory / name
    result[name] = {"bytes": path.stat().st_size}
print(json.dumps(result, indent=2))
PY
