#!/usr/bin/env bash
set -euo pipefail
umask 077
cd /opt/copilot-closed
[[ $(id -u) = 0 && ${SSH_CONNECTION##* } = 22 ]]
[[ $(cat /etc/copilot-closed/session-check.ok) = verified ]]
python3 /etc/copilot-closed/sessions.py health
stamp=$(bash infra/lite/backup.sh | awk '/^Verified backup /{print $3}')
[[ "$stamp" =~ ^[0-9]{8}T[0-9]{6}Z$ ]]
folder=/var/backups/copilot-closed/$stamp
[[ $(cat "$folder/VERIFIED") = "$stamp" ]]
(cd "$folder" && sha256sum -c SHA256SUMS)
systemd-analyze verify "$PWD"/infra/lite/copilot-closed-backup.{service,timer}
for unit in copilot-closed-backup.service copilot-closed-backup.timer; do
  if [[ -e /etc/systemd/system/$unit ]]; then
    cmp "infra/lite/$unit" "/etc/systemd/system/$unit"
  else
    install -m 0644 "infra/lite/$unit" "/etc/systemd/system/$unit"
  fi
done
systemctl daemon-reload
systemctl enable --now copilot-closed-backup.timer
systemctl is-active --quiet copilot-closed-backup.timer
echo "VERIFIED=$stamp"
