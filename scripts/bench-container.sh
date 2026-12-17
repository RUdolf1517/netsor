#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
image=${1:?image}
limit=${2:?memory}
job=${3:?workload}
[[ $limit == 512m || $limit == 1g ]]
[[ $job == inbox || $job == media || $job == codec ]]
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
  --memory "$limit" --memory-swap "$limit" \
  -v "$PWD/tests/bench_$job.py:/app/workload.py:ro" \
  -v "$PWD/tests/bench_monitor.py:/app/monitor.py:ro" \
  -e NETSOR_ENGINE=/usr/local/bin/netsor-engine \
  -e NETSOR_SHACHOFEN_BIN=/usr/local/bin/shachofen \
  -e NETSOR_BENCH_EVENTS="${NETSOR_BENCH_EVENTS:-100000}" \
  -e NETSOR_BENCH_MB="${NETSOR_BENCH_MB:-45}" \
  -e NETSOR_WORKERS="${NETSOR_WORKERS:-1}" \
  -e NETSOR_ECC="${NETSOR_ECC:-0}" -e NETSOR_COMPRESS="${NETSOR_COMPRESS:-0}" \
  "$image" python -u monitor.py
