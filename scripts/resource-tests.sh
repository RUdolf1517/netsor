#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export NETSOR_ENGINE="$PWD/target/release/netsor-engine"
test -x "$NETSOR_ENGINE"
test -x target/shachofen/release/shachofen
test -x .venv/bin/python
status=0
for limit in 512M 1G; do
    for workload in tests.bench_inbox tests.bench_media; do
        echo "Running $workload with MemoryMax=$limit"
        systemd-run --user --wait --pipe --collect --working-directory="$PWD" \
            -p MemoryAccounting=yes -p MemoryMax="$limit" -p MemorySwapMax=0 \
            -p RuntimeMaxSec=4h --setenv=NETSOR_ENGINE="$NETSOR_ENGINE" \
            "$PWD/.venv/bin/python" -m "$workload" || status=1
    done
done
exit "$status"
