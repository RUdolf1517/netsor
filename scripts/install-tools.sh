#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]]
install -m755 deployment/token.py /usr/local/sbin/netsor-token
install -m755 deployment/updates.py /usr/local/sbin/netsor-stage
install -m755 deployment/s3.py /usr/local/sbin/netsor-s3
install -m644 deployment/systemd/netsor-{stage.service,stage.timer,s3.service} /etc/systemd/system/
install -d /etc/systemd/system/netsor-backup.service.d
printf '[Unit]\nOnSuccess=netsor-s3.service\n' >/etc/systemd/system/netsor-backup.service.d/remote.conf
systemctl daemon-reload
if [[ -f /etc/netsor/updates.env ]]; then
    systemctl enable --now netsor-stage.timer
fi
