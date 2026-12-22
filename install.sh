#!/usr/bin/env bash
# Standalone installer. Keep execution at the end so a partial download cannot start a build.
set -euo pipefail

fail() { printf 'NETSOR: %s\n' "$*" >&2; exit 1; }

bootstrap() (
    local mode=${1:-} operation=install work revision tool
    [[ $# == 1 ]] || fail 'Usage: install.sh docker|native|update|enable-updates'
    case "$mode" in
        docker|native)
            [[ ! -e /var/lib/netsor-control/current ]] || fail 'Already installed. Use update.'
            ;;
        update|enable-updates)
            [[ -s /var/lib/netsor-control/mode ]] || fail 'No managed installation found.'
            mode=$(</var/lib/netsor-control/mode)
            [[ $mode == docker || $mode == native ]] || fail 'Unknown installation mode.'
            operation=stage
            if [[ $1 == enable-updates ]]; then operation=tools; fi
            ;;
        *) fail 'Usage: install.sh docker|native|update|enable-updates' ;;
    esac
    for tool in curl python3 systemctl tar sha256sum flock; do
        command -v "$tool" >/dev/null || fail "Missing $tool. See docs/install.md."
    done
    if (( EUID != 0 )); then command -v sudo >/dev/null || fail 'Install sudo or run as root.'; fi
    if [[ $operation == tools ]]; then
        echo "Enabling owner checks and daily 06:00 updates from trusted main."
    elif [[ $mode == docker ]]; then
        docker compose version || fail 'Install Docker Engine and the Compose plugin first.'
    else
        python3.12 --version && cargo --version || fail 'Install Python 3.12 and Rust 1.88+ first.'
    fi
    # stdin may contain this script. Only the controlling terminal may supply credentials.
    if [[ $operation == install ]]; then
        exec 3</dev/tty || fail 'Open a terminal to enter the owner ID and bot token.'
    fi
    work=$(mktemp -d "${TMPDIR:-$HOME}/.netsor-build.XXXXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    cd "$work"
    echo "Downloading NETSOR main for $mode..."
    curl -q --proto '=https' -fsSL --retry 3 --connect-timeout 15 --max-time 180 \
        https://codeload.github.com/RUdolf1517/netsor/tar.gz/refs/heads/main -o source.tar.gz
    revision=$(python3 -I - <<'PY'
import re
import tarfile
from pathlib import PurePosixPath

with tarfile.open("source.tar.gz","r:gz") as archive:
    revision = archive.pax_headers.get("comment","")
    if not re.fullmatch(r"[a-f0-9]{64}",revision):
        raise SystemExit("Missing NETSOR SHA-256 commit ID")
    for item in archive.getmembers():
        path = PurePosixPath(item.name)
        if (not path.parts or path.parts[0] != "netsor-main" or ".." in path.parts
                or not (item.isfile() or item.isdir()) or path.name == ".env"):
            raise SystemExit("Unexpected source archive member")
        archive.extract(item, set_attrs=False)
    print(revision)
PY
    )
    cd netsor-main
    chmod +x scripts/*.sh scripts/netsorctl
    export NETSOR_ARCHIVE_REVISION="$revision"
    unset NETSOR_CODEC_SOURCE
    echo "NETSOR commit $revision"
    if [[ $operation == tools ]]; then
        local elevate=()
        if (( EUID != 0 )); then elevate=(sudo); fi
        "${elevate[@]}" bash scripts/install-tools.sh --daily
        "${elevate[@]}" systemctl start netsor-update.service
    elif [[ $operation == install ]]; then
        bash scripts/vps.sh "$mode" install <&3
    else
        bash scripts/vps.sh "$mode" stage </dev/null
    fi
)
bootstrap "$@"
