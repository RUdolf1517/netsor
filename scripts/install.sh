#!/bin/bash
# Invoked by vps.sh. Only trusted, locally built artifacts may be installed.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."
mode=${1:-native}
operation=${2:-install}
release=${3:-local-$(date -u +%Y%m%d%H%M%S)}
[[ $EUID == 0 && $release =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]+$ ]]
[[ $mode == native || $mode == docker ]]
[[ $operation == install || $operation == stage ]]
app=/opt/netsor
state=/var/lib/netsor-control
dir=$app/releases/$release
exec 9>/run/netsor-maintenance.lock
flock -w 60 9
if [[ $operation == stage ]]; then
    if [[ -n ${NETSOR_VERIFIED_REV:-} ]]; then
        [[ $(<"$state/current") == "$NETSOR_EXPECT_CURRENT" && $(<"$state/staged") == "$NETSOR_EXPECT_STAGED" ]]
    fi
    [[ -s $state/current && $(<"$state/mode") == "$mode" ]] || { echo 'Install in the same mode first.' >&2; exit 1; }
    [[ "$app/current" -ef "$app/releases/$(<"$state/current")" && $(<"$state/current") != "$(<"$state/staged")" ]] ||
        { echo 'Run netsorctl status to reconcile the active release first.' >&2; exit 1; }
else
    [[ ! -e $state/current ]] || { echo 'Already installed. Use stage.' >&2; exit 1; }
    grep -Eq '^NETSOR_OWNER_ID=[1-9][0-9]+$' .env
    grep -Eq '^NETSOR_BOT_TOKEN=[0-9]+:[a-zA-Z0-9_-]+$' .env
    getent passwd netsor >/dev/null || useradd --system --user-group --home-dir /var/lib/netsor --shell /usr/sbin/nologin netsor
    install -d -m755 "$app/releases" "$state"
    install -d -m700 /etc/netsor /var/backups/netsor
    install -d -o netsor -g netsor -m700 /var/lib/netsor "$state/inbox"
fi
if [[ $mode == native ]]; then
    mkdir -m755 "$dir"
    install -d -m755 "$dir"/{bin,bot}
    install -m755 target/release/netsor-engine target/shachofen/release/shachofen target/shachofen/release/netsor-v2 "$dir/bin/"
    install -m644 bot/*.py "$dir/bot/"
    python3.12 -m venv "$dir/.venv"
    "$dir/.venv/bin/pip" install -r requirements.txt
    (cd "$dir" && "$dir/.venv/bin/python" -B -c 'import bot.main, chess, cairosvg, dotenv')
    "$dir/bin/shachofen" --version | grep 'experimental v2'
else
    [[ ! "$app/current" -ef "$dir" ]] || { echo 'Release already active.' >&2; exit 1; }
    if [[ $operation == stage ]]; then
        [[ $(<"$state/current") != "$release" ]]
    fi
    tmp=$(mktemp -d "$app/releases/.docker.XXXXXXXX")
    trap 'rm -rf -- "$tmp"' EXIT
    if [[ -n ${4:-} ]]; then
        [[ $4 =~ ^[0-9a-f]{64}$ ]]
        docker tag "netsor:ci-$4" "netsor:$release"
    fi
    docker image inspect "netsor:$release" >/dev/null
    install -m644 compose.yaml "$tmp/"
    uid=$(id -u netsor)
    gid=$(id -g netsor)
    printf 'RELEASE=%s\nAPP_UID=%s\nAPP_GID=%s\n' "$release" "$uid" "$gid" > "$tmp/compose.env"
    chmod 755 "$tmp"
    if [[ -e $dir || -L $dir ]]; then
        # A previous attempt may have published the directory just before exiting.
        [[ $operation == stage && -d $dir && ! -L $dir ]]
        diff -qr --no-dereference "$tmp" "$dir"
    else
        mv -T "$tmp" "$dir"
    fi
fi
if [[ $operation == stage ]]; then
    if [[ -n ${NETSOR_VERIFIED_REV:-} ]]; then
        [[ ${NETSOR_VERIFIED_REV} =~ ^[0-9a-f]{64}$ && $release == *-"${NETSOR_VERIFIED_REV:0:12}"-* ]]
        printf '%s %s\n' "$release" "$NETSOR_VERIFIED_REV" > "$state/.verified"
        mv -Tf "$state/.verified" "$state/verified"
    else
        rm -f "$state/verified"
    fi
    echo "$release" > "$state/.staged"
    mv -Tf "$state/.staged" "$state/staged"
    echo "Prepared $release. Open /server in Telegram or run sudo netsorctl update."
    exit 0
fi
key=/etc/netsor/master.key
umask 077
if [[ ! -e $key ]]; then
    [[ ! -e /var/lib/netsor/archive.db ]] || { echo 'Restore the original key first.' >&2; exit 1; }
    (set -C; head -c 32 /dev/urandom > "$key")
fi
[[ $(wc -c < "$key") -eq 32 ]]
chmod 600 "$key"
if [[ $mode == docker ]]; then
    chgrp netsor "$key"
    chmod 440 "$key"
fi
grep -E '^NETSOR_(OWNER_ID|BOT_TOKEN|BOT_API_URL)=' .env > /etc/netsor/bot.env
grep -E '^NETSOR_(OWNER_ID|RETENTION_DAYS|MARKDOWN_THRESHOLD|COMPACT|COMPRESS|ECC|WORKERS|DEDUP|QUOTA_MIB|MIN_FREE_MIB|SCRATCH_FREE_MIB|BACKUP_QUOTA_MIB)=' .env > /etc/netsor/engine.env
cat >> /etc/netsor/engine.env <<'ENV'
NETSOR_DATABASE_PATH=/var/lib/netsor/archive.db
NETSOR_BACKUP_MARKER=/var/lib/netsor/backup-state/netsor-verified.timestamp
NETSOR_SHACHOFEN_BIN=/opt/netsor/current/bin/shachofen
NETSOR_RUNTIME_DIR=/run/netsor
ENV
printf 'NETSOR_RUNTIME_DIR=/run/netsor\nNETSOR_MANAGED=1\n' >> /etc/netsor/bot.env
chmod 600 /etc/netsor/*.env
umask 022
ln -sT "$dir" "$app/current"
install -m755 scripts/netsorctl /usr/local/sbin/netsorctl
install -m644 deployment/systemd/netsor-control.* /etc/systemd/system/
if [[ $mode == docker ]]; then
    units=(netsor-docker.service)
else
    units=(netsor-engine.service netsor-bot.service)
fi
for unit in "${units[@]}"; do install -m644 "deployment/systemd/$unit" /etc/systemd/system/; done
printf '%s\n' "$mode" > "$state/mode"
printf '%s\n' "$release" > "$state/current"
: > "$state/staged"
: > "$state/result"
systemctl daemon-reload
systemctl enable --now netsor-control.path "${units[@]}"
scripts/install-backups.sh
scripts/install-tools.sh --daily
echo "Installed $release. Check /server or sudo netsorctl status."
