#!/usr/bin/env bash
# Called only from the pinned candidate tree. No connection to existing services.
set -euo pipefail
export MSYS_NO_PATHCONV=1
id=${BUILD_PROJECT:?Run via ClosedVps.ps1}
[[ $id =~ ^closedcheck[0-9a-f]{24}$ ]] || exit 1
net=$id-net
pg=$id-pg
q=$id-q
vol=$id-vol
copy=$id-copy
test_image=$id:test
owned() {
  [[ $(docker "$1" inspect -f "$3" "$2" 2>/dev/null | tr -d '\r') = "$id" ]]
}
resource_label='{{index .Labels "copilot.test"}}'
container_label='{{index .Config.Labels "copilot.test"}}'
cleanup() {
  result=$?
  trap - EXIT
  set +e
  for c in "$pg" "$q"; do
    if owned container "$c" "$container_label"; then docker container rm -fv "$c" >/dev/null || result=1; fi
  done
  for v in "$vol" "$copy" "$id-pgdata"; do
    if owned volume "$v" "$resource_label"; then docker volume rm "$v" >/dev/null || result=1; fi
  done
  if owned network "$net" "$resource_label"; then docker network rm "$net" >/dev/null || result=1; fi
  if owned image "$test_image" "$container_label"; then docker image rm --no-prune "$test_image" >/dev/null || result=1; fi
  exit "$result"
}
docker network create --internal --label copilot.test="$id" "$net" >/dev/null
trap cleanup EXIT
owned network "$net" "$resource_label"
docker build --builder "$DOCKER_CONTEXT" --platform linux/amd64 --label copilot.test="$id" -t "$test_image" -f - . <<'DOCKER'
FROM python:3.13-slim
WORKDIR /app
COPY backend /app/backend
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && python -m pip install --no-cache-dir -e './backend[dev]' -c backend/requirements.lock && python -m pip check
DOCKER
owned image "$test_image" "$container_label"
for v in "$vol" "$copy" "$id-pgdata"; do
  docker volume create --label copilot.test="$id" "$v" >/dev/null
  owned volume "$v" "$resource_label"
done
export POSTGRES_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 24)
export COPILOT_TEST_DATABASE_URL="postgresql+asyncpg://tester:$POSTGRES_PASSWORD@pg:5432/disposable"
docker run -d --name "$pg" -v "$id-pgdata:/var/lib/postgresql/data" --network "$net" --network-alias pg --label copilot.test="$id" -e POSTGRES_PASSWORD -e POSTGRES_USER=tester -e POSTGRES_DB=disposable postgres:17-alpine >/dev/null
start_index() {
  docker run -d --name "$q" --network "$net" --network-alias qdrant --label copilot.test="$id" -e QDRANT__TELEMETRY_DISABLED=true -v "$1:/qdrant/storage" qdrant/qdrant:v1.20.2 >/dev/null
  docker run -i --rm --network "$net" "$test_image" python - <<'PY'
import urllib.request,time
for _ in range(60):
    try:
        if urllib.request.urlopen('http://qdrant:6333/readyz', timeout=2).status==200: break
    except OSError: time.sleep(1)
else: raise SystemExit("Qdrant unavailable")
PY
}
start_index "$vol"
for n in {1..60}; do
  if docker exec "$pg" pg_isready -q -h 127.0.0.1 -U tester -d disposable; then break; fi
  sleep 1
done
docker exec "$pg" pg_isready -h 127.0.0.1 -U tester -d disposable
docker run --rm --network "$net" -e COPILOT_TEST_DATABASE_URL -e COPILOT_TEST_QDRANT_URL=http://qdrant:6333 "$test_image" sh -ec '
python -V
pytest -q --tb=short -rs backend/tests/integration --junitxml=/tmp/summary.xml
python -c "import xml.etree.ElementTree as ET; cases=list(ET.parse(\"/tmp/summary.xml\").iter(\"testcase\")); assert any(c.get(\"name\")==\"test_daily_journey\" for c in cases) and not any(c.find(\"skipped\") is not None for c in cases)"'
export PROBE_KEY PROBE_ID
PROBE_KEY=$(openssl rand -base64 32 | tr '/+' '_-')
PROBE_ID=$(openssl rand -hex 8)
restore_probe() {
  docker run --rm -i --network "$net" -e COPILOT_TEST_DATABASE_URL -e PROBE_KEY -e PROBE_ID "$test_image" python - "$1" < infra/lite/restore_probe.py
}
restore_probe seed
docker exec "$pg" sh -ec 'pg_dump -Fc -U tester disposable > /tmp/verify.dump; createdb -U tester restored; pg_restore -e -U tester -d restored /tmp/verify.dump'
[[ $(docker exec "$pg" psql -U tester -d restored -XAtc "select version_num from alembic_version" | tr -d '\r') = lite_20261223_01 ]]
restore_probe verify
unset PROBE_KEY PROBE_ID
docker run --rm -i --network "$net" "$test_image" python - <<'PY'
import httpx
c=httpx.Client(base_url='http://qdrant:6333')
c.put('/collections/check',json={'vectors':{'size':2,'distance':'Cosine'}}).raise_for_status()
c.put('/collections/check/points?wait=true',json={'points':[{'id':1,'vector':[1,0],'payload':{'owner':'one','segment':'verified'}},{'id':2,'vector':[1,0],'payload':{'owner':'two'}}]}).raise_for_status()
PY
owned container "$q" "$container_label"
docker stop "$q" >/dev/null
owned container "$q" "$container_label"
docker rm -v "$q" >/dev/null
docker run --rm --network none -v "$vol:/original:ro" -v "$copy:/restored" postgres:17-alpine sh -ec 'cp -a /original/. /restored/'
start_index "$copy"
docker run --rm -i --network "$net" "$test_image" python - <<'PY'
import httpx
r=httpx.post('http://qdrant:6333/collections/check/points/query',json={'query':[1,0],'with_payload':True,'filter':{'must':[{'key':'owner','match':{'value':'one'}}]}})
r.raise_for_status()
assert [p['payload'] for p in r.json()['result']['points']]==[{'owner':'one','segment':'verified'}]
print('ISOLATED_PG17_QDRANT_RESTORE_OK')
PY
