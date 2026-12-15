#!/bin/bash
# Build as the checkout owner. Escalate only for host setup and Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-}
operation=${2:-install}
case "$mode:$operation" in
    native:install|docker:install|native:stage|docker:stage) ;;
    *) echo "Usage: scripts/vps.sh native|docker [install|stage]" >&2; exit 2 ;;
esac
root=()
if (( EUID != 0 )); then root=(sudo); fi
command -v systemctl >/dev/null
if [[ $operation == install ]]; then
    if [[ ! -s .env ]]; then
        umask 077
        read -rp 'Owner Telegram ID: ' owner
        read -rsp 'Bot token: ' token
        echo
        [[ $owner =~ ^[1-9][0-9]+$ && $token =~ ^[0-9]+:[a-zA-Z0-9_-]+$ ]]
        printf 'NETSOR_OWNER_ID=%s\nNETSOR_BOT_TOKEN=%s\n' "$owner" "$token" > .env
        umask 022
    fi
    chmod 600 .env
    grep -Eq '^NETSOR_OWNER_ID=[1-9][0-9]+$' .env
    grep -Eq '^NETSOR_BOT_TOKEN=[0-9]+:[a-zA-Z0-9_-]+$' .env
fi
version=$(awk -F '"' '/^version =/{print $2; exit}' Cargo.toml)
release=$version-$(git rev-parse --short HEAD)-$(date -u +%Y%m%d%H%M%S)
case "$mode" in
    docker)
        "${root[@]}" docker compose version
        scripts/codec-source.sh "${NETSOR_CODEC_SOURCE:-target/upstream}"
        "${root[@]}" docker build -t "netsor:$release" .
        ;;
    native)
        python3.12 --version
        cargo build --locked --release
        scripts/build-codec.sh "${NETSOR_CODEC_SOURCE:-target/upstream}"
        ;;
esac
"${root[@]}" scripts/install.sh "$mode" "$operation" "$release"
