#!/bin/bash
# Fast-forward the operator's checkout before preparing a candidate.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=$(cat /var/lib/netsor-control/mode)
[[ $mode == native || $mode == docker ]]
[[ $(git branch --show-current) == main ]] || { echo "Switch to main first." >&2; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo "Use a clean checkout." >&2; exit 1; }
git pull --ff-only origin main
exec scripts/vps.sh "$mode" stage
