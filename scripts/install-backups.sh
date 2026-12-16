#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=$(cat /var/lib/netsor-control/mode)
[[ $EUID == 0 && ( $mode == native || $mode == docker ) ]]
install -d -o netsor -g netsor -m700 /var/backups/netsor-daily /var/lib/netsor/backup-state
if ! grep -q '^NETSOR_BACKUP_MARKER=' /etc/netsor/engine.env; then
    printf '\nNETSOR_BACKUP_MARKER=/var/lib/netsor/backup-state/netsor-verified.timestamp\n' >>/etc/netsor/engine.env
fi
install -m644 "deployment/systemd/netsor-backup-$mode.service" /etc/systemd/system/netsor-backup.service
install -m644 deployment/systemd/netsor-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now netsor-backup.timer
