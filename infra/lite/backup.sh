#!/usr/bin/env bash
# Closed profile only. The verification database never shares storage or networking.
set -euo pipefail
umask 077
project=copilot-lite
base=/var/backups/copilot-closed
[[ -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]]
[[ $(docker context inspect --format '{{.Endpoints.docker.Host}}') == unix:///var/run/docker.sock ]]
install -d -m 700 "$base"
exec 9>"$base/.lock"
flock -n 9
service_id() {
  local id
  id=$(docker ps --no-trunc -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=$1")
  [[ "$id" =~ ^[0-9a-f]{64}$ ]] || { echo "Expected exactly one running $1" >&2; return 1; }
  printf '%s' "$id"
}
pg=$(service_id postgres)
api=$(service_id api)
image=$(docker inspect -f '{{.Image}}' "$pg")
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
[[ $(docker inspect -f '{{.Config.Image}}' "$pg") == postgres:17-alpine ]]
[[ $(docker inspect -f '{{.Config.Image}}' "$api") == copilot-api:lite-23 ]]
free=$(df --output=avail -BM "$base" | tail -1 | tr -dc 0-9)
((free > 3072)) || { echo "Insufficient backup reserve"; exit 1; }
snapshot=$(mktemp -d "$base/partial-XXXXXXXX")
stamp=$(date -u +%Y%m%dT%H%M%SZ)
cd "$snapshot"
docker exec "$pg" sh -ec 'exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > database.dump
docker exec "$api" sh -ec 'test "$COPILOT_AI_USAGE_DIR" = /var/lib/copilot/budget/usage &&
  test "$COPILOT_TRANSCRIPTION_PROVIDER" = disabled &&
  test "$COPILOT_GIGACHAT_ENABLED" = false &&
  test "$COPILOT_SEMANTIC_ENABLED" = false &&
  test "$COPILOT_TELEGRAM_TRANSPORT" = disabled &&
  exec tar -C /var/lib/copilot/budget -cf - .' > budget.tar
printf '%s\n' "$image" > postgres.image
sha256sum database.dump budget.tar postgres.image > SHA256SUMS
sha256sum -c SHA256SUMS
python3 - <<'PY'
import hashlib
import json
import tarfile
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(dir=".") as scratch, tarfile.open("budget.tar") as archive:
    root = Path(scratch)
    for member in archive:
        path = Path(member.name)
        if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
            raise SystemExit("Unsafe budget archive member")
        dest = root / path
        if member.isdir():
            dest.mkdir(exist_ok=True, parents=True)
            continue
        dest.parent.mkdir(exist_ok=True, parents=True)
        data = archive.extractfile(member).read()
        with dest.open("xb") as restored:
            restored.write(data)
        if hashlib.sha256(dest.read_bytes()).digest() != hashlib.sha256(data).digest():
            raise SystemExit("Budget restore mismatch")
        if dest.suffix == ".json":
            record = json.loads(dest.read_bytes())
            if dest.parent == root / "usage" and record["request_id"] != dest.stem:
                raise SystemExit("Usage ID mismatch")
            if dest.parent == root and (type(record["count"]) is not int or record["count"] < 0):
                raise SystemExit("Invalid pilot count")
    if not (root / "usage").is_dir():
        raise SystemExit("Missing AI journal directory")
PY
test_id=$(docker run --pull=never --rm -d --network none --memory 256m --memory-swap 256m --cpus 0.15 \
  --label "copilot.restore-check=$stamp" --entrypoint sh "$image" -ec \
  'export POSTGRES_PASSWORD=$(cat /proc/sys/kernel/random/uuid); exec docker-entrypoint.sh postgres -c shared_buffers=32MB -c max_connections=12 -c listen_addresses=')
[[ "$test_id" =~ ^[0-9a-f]{64}$ ]]
cleanup() {
  docker stop -t 20 "$test_id" >/dev/null
}
trap cleanup EXIT
for i in {1..90}; do
  if docker exec "$test_id" sh -ec 'test "$(cat /proc/1/comm)" = postgres && pg_isready -q -U postgres'; then break; fi
  sleep 1
done
docker exec "$test_id" sh -ec 'test "$(cat /proc/1/comm)" = postgres && pg_isready -q -U postgres'
docker exec "$test_id" createdb -U postgres restore_check
docker exec -i "$test_id" pg_restore -U postgres -d restore_check --exit-on-error --no-owner --no-acl < database.dump
check=$(docker exec "$test_id" psql -XAt -v ON_ERROR_STOP=1 -U postgres -d restore_check \
  -c 'SELECT version_num FROM alembic_version' -c 'SELECT count(*) FROM users')
[[ "$check" =~ ^lite_20261223_01[[:space:]][0-9]+$ ]]
docker exec "$test_id" psql -XAt -v ON_ERROR_STOP=1 -U postgres -d restore_check -c 'SELECT id,config FROM system_policy WHERE id=1' -c 'SELECT access_role,preferences FROM users' -c 'SELECT count(*) FROM control_events' >/dev/null
printf '%s\n' "$stamp" > VERIFIED
mv -T --no-clobber "$snapshot" "$base/$stamp"
test ! -e "$snapshot"
printf 'Verified backup %s\n' "$stamp"
