#!/usr/bin/env bash
# First installation only. Invoked from a new, owner-only transfer directory.
set -euo pipefail
umask 077
export LC_ALL=C
here=$PWD
[[ $here =~ ^/root/copilot-transfer-[a-f0-9]{16}$ ]]
sha=$1
[[ $sha =~ ^[0-9a-f]{40}$ ]]
version=lite-23
sha256sum --quiet -c SHA256SUMS
bash check-server.sh "$(du -sb . | cut -f1)"
python3 - "$sha" <<'PY'
import json,sys
m=json.load(open('copilot-release-lite-23.manifest.json'))
if m['commit']!=sys.argv[1] or m['alembic_head']!='lite_20261223_01' or m['model_weights_included'] or len(m['images'])!=4: raise SystemExit('Manifest mismatch')
PY
python3 - "$sha" <<'PY'
import sys,json
result=json.load(open("benchmark.json"))
if not (result["target_seconds"]==1800 and not result["diagnostic"] and result["errors"]==0 and result["users"]==5 and result["requests"]>=1500 and result["mock_sync"] and result["free_mib"]>=3072 and result["reserved_mib"]>=880 and result["archive_commit"]==sys.argv[1] and result["commit"]==sys.argv[1] and result["duration_seconds"]>=1800 and result["passed"] and result["p95_ms"]<=3000 and result["archive_sha256"]==open("copilot-images-lite-23.tar.sha256").read().split()[0]):raise SystemExit("LITE gate failed")
PY
mkdir -m 700 before
dpkg-query -W > before/packages
systemctl list-units --type=service --no-pager > before/services
ss -lntup > before/listeners
ip route > before/routes
if command -v nft >/dev/null; then nft list ruleset > before/nft; fi
if command -v ufw >/dev/null; then ufw status > before/ufw; fi
cat > before/rollback <<'EOF'
#!/bin/bash
set -eu
cd /opt/copilot-closed
systemctl disable --now copilot-lite.service copilot-metrics.service
if [[ -f /etc/systemd/system/copilot-closed-backup.timer ]]; then systemctl disable --now copilot-closed-backup.timer; fi
docker compose --env-file /etc/copilot-closed/closed.env -p copilot-lite -f infra/compose.prod.yml -f infra/compose.closed.yml -f infra/compose.lite.yml -f infra/compose.lite-host.yml stop
EOF
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get update > before/apt-update.log
packages=(docker.io docker-compose-v2 python3 util-linux ca-certificates)
apt-get -s --no-install-recommends --no-upgrade --no-remove install "${packages[@]}" > before/plan
engine_version=$(apt-cache policy docker.io | awk '/Candidate:/ {print $2}')
dpkg --compare-versions "$engine_version" ge 28.0.0 || { echo 'Review Docker version before install'; exit 1; }
if grep -Eq '^Remv |^Inst [^ ]+ \[' before/plan; then echo 'Review package changes before continuing'; exit 1; fi
apt-get install -y --no-install-recommends --no-upgrade --no-remove "${packages[@]}" > before/install.log
systemctl enable --now docker
[[ $(docker version --format '{{.Server.Os}}/{{.Server.Arch}}') = linux/amd64 ]]
[[ $(docker context inspect --format '{{.Endpoints.docker.Host}}') = unix:///var/run/docker.sock ]]
[[ -z $(docker ps -aq) && -z $(docker image ls -q) && -z $(docker volume ls -q) ]]
dpkg --compare-versions "$(docker version --format '{{.Server.Version}}')" ge 28.0.0
docker compose version
bash offline_load.sh "$version" --verify-import
mkdir -m 700 /opt/copilot-closed /etc/copilot-closed
tar -xzf "copilot-release-$version.tar.gz" -C /opt/copilot-closed --no-same-owner
cd /opt/copilot-closed
python3 - <<'PY'
import secrets,base64
with open('/etc/copilot-closed/closed.env','x') as out:
    print('APP_VERSION=lite-23','DOMAIN=localhost','ACME_EMAIL=local@example.invalid','POSTGRES_USER=closed','POSTGRES_DB=closed','POSTGRES_PASSWORD='+secrets.token_hex(32),'CREDENTIAL_ENCRYPTION_KEY='+base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),sep='\n',file=out)
PY
stack=(docker compose --env-file /etc/copilot-closed/closed.env -p copilot-lite -f infra/compose.prod.yml -f infra/compose.closed.yml -f infra/compose.lite.yml -f infra/compose.lite-host.yml)
install -m 755 infra/scripts/host_metrics.py /usr/local/lib/copilot-host-metrics.py
install -m 644 infra/copilot-{metrics,lite}.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now copilot-metrics.service
for i in {1..30}; do test ! -s /run/copilot-metrics/metrics.json || break; sleep 1; done
test -s /run/copilot-metrics/metrics.json
python3 - <<'PY'
import json,time
for _ in range(25):
    sample=json.load(open("/run/copilot-metrics/metrics.json"))
    if len(sample["history"])>=3 and 0<=time.time()-sample["timestamp"]<=20:
        break
    time.sleep(1)
else:
    raise SystemExit("Host metrics unavailable")
if sample["available"] < 1088+128 or sample["disk_free"]<3072 or sample["paused_until"]>time.time():
    raise SystemExit("Insufficient headroom after Docker installation")
PY
"${stack[@]}" config --format json | python3 "$here/guard.py"
trap 'echo "Startup failed. Stopping only the new closed stack." >&2; "${stack[@]}" stop || true' ERR
systemctl start copilot-lite.service
"${stack[@]}" cp caddy:/data/caddy/pki/authorities/local/root.crt /etc/copilot-closed/root.crt
install -m 700 "$here/finish.sh" /etc/copilot-closed/finish.sh
install -m 700 "$here/sessions.py" /etc/copilot-closed/sessions.py
install -m 700 "$here/before/rollback" /etc/copilot-closed/rollback
python3 /etc/copilot-closed/sessions.py health
test "$("${stack[@]}" exec -T postgres psql -U closed -d closed -XAtc 'select version_num from alembic_version')" = lite_20261223_01
test "$("${stack[@]}" exec -T postgres psql -U closed -d closed -XAtc 'select count(*) from users')" = 0
test "$("${stack[@]}" port caddy 443)" = 127.0.0.1:8443
mkdir -m 700 "$here/recovery"
install -m 600 /etc/copilot-closed/closed.env "$here/recovery/closed.env"
"${stack[@]}" exec -T caddy tar -C /data -cf - . > "$here/recovery/caddy_data.tar"
(cd "$here/recovery"; tar -tf caddy_data.tar | grep 'pki/authorities/local/root.crt$' >/dev/null; sha256sum closed.env caddy_data.tar > SHA256SUMS; sha256sum --quiet -c SHA256SUMS)
sha256sum /etc/copilot-closed/root.crt
systemctl enable copilot-lite.service
echo CLOSED_INSTALLED
