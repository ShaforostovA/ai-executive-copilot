#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
fail() { echo "STOP: $*" >&2; exit 1; }
[[ $(id -u) = 0 && ${SSH_CONNECTION##* } = 22 ]] || fail 'wrong SSH user or port'
ip -4 -o addr show | grep -q ' 152\.228\.118\.239/' || fail 'wrong VPS'
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 ]] || fail 'review OS or architecture'
cpu=$(nproc)
ram=$(awk '/^MemTotal:/ {print int($2/1024)}' /proc/meminfo)
echo "Ubuntu 24.04 amd64, CPU=$cpu, RAM=$ram MiB"
available=$(awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo)
swap=$(awk '/^SwapTotal:/{print int($2/1024)}' /proc/meminfo)
((cpu >= 1 && ram >= 1968 && swap >= 511 && available >= 1344)) || fail 'LITE requires 1968 MiB total, 1344 MiB available and 511 MiB swap'
[[ -f /sys/fs/cgroup/cgroup.controllers ]] || fail 'cgroup v2 required'
awk '$1 > 0.8 {exit 1}' /proc/loadavg || fail 'host load too high'
for dir in /root /opt /var/lib /var/backups; do
  free=$(df -B1 --output=avail "$dir" | tail -1)
  ((free > 3 * ${1:-0} + 6442450944)) || fail "insufficient space: $dir"
done
for port in 80 443 8443; do
  listeners=$(ss -H -ltn "sport = :$port")
  [[ -z "$listeners" ]] || fail "occupied TCP $port"
done
other=$(ss -H -ltn | awk '$4 !~ /:22$/ && $4 !~ /^127\./ && $4 !~ /^\[::1\]/ {print $4}')
[[ -z $other ]] || fail 'additional listening service, review privately'
for path in /etc/systemd/system/copilot-{lite,metrics}.service /usr/local/lib/copilot-host-metrics.py /run/copilot-metrics /opt/copilot-closed /etc/copilot-closed /var/backups/copilot-closed /etc/systemd/system/copilot-closed-backup.* /var/lib/postgresql /var/lib/mysql /var/lib/docker /var/lib/containerd /var/www /etc/docker; do
  [[ ! -e $path && ! -L $path ]] || fail "existing data or configuration at $path"
done
[[ -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} && -z ${COMPOSE_FILE:-} ]] || fail 'Docker overrides present'
for tool in docker podman containerd nginx apache2 caddy; do
  if command -v "$tool" >/dev/null; then fail "existing software: $tool, review before changes"; fi
done
running=$(systemctl list-units --type=service --state=running --no-legend --plain --no-pager | awk '{print $1}')
while read -r unit; do
  case "$unit" in
    atop.service|atopacct.service|cron.service|dbus.service|getty@*.service|serial-getty@*.service|ModemManager.service|multipathd.service|polkit.service|qemu-guest-agent.service|rsyslog.service|ssh.service|systemd-*.service|udisks2.service|unattended-upgrades.service|upower.service|user@*.service) ;;
    *) fail "new service $unit, review before changes";;
  esac
done <<< "$running"
python3 - <<'PY'
import ipaddress,json,subprocess
for route in json.loads(subprocess.check_output(['ip','-j','-4','route'])):
    dst=route.get('dst','default')
    if dst!='default' and ipaddress.ip_network(dst,strict=False).overlaps(ipaddress.ip_network('172.30.0.0/24')):
        raise SystemExit('Docker subnet conflict')
PY
echo SERVER_CHECK_OK
exit 0
