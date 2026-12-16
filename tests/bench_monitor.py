"""Measure the whole isolated PID namespace including short-lived CLI children."""

import json
import subprocess
import sys
import time
from pathlib import Path


def main():
    task = subprocess.Popen([sys.executable, "-u", "workload.py"])
    rss = memory = disk = 0
    while task.poll() is None:
        total = 0
        for path in Path("/proc").glob("[0-9]*/status"):
            try:
                for line in path.read_text().splitlines():
                    if line.startswith("VmRSS:"):
                        total += int(line.split()[1])
            except OSError:
                continue
        rss = max(rss, total)
        try:
            memory = max(memory, int(Path("/sys/fs/cgroup/memory.current").read_text()))
            disk = max(
                disk,
                sum(p.stat().st_size for p in Path("/tmp").rglob("*") if p.is_file()),
            )
        except OSError:
            pass
        time.sleep(0.1)
    peak = Path("/sys/fs/cgroup/memory.peak")
    try:
        kernel_peak = int(peak.read_text())
    except (OSError, ValueError):
        kernel_peak = None
    print(
        json.dumps(
            {
                "sampled_total_rss_kib": rss,
                "sampled_cgroup_bytes": memory,
                "scratch_peak_bytes": disk,
                "kernel_cgroup_peak_bytes": kernel_peak,
                "workload_exit_code": task.returncode,
            }
        )
    )
    sys.exit(task.returncode)


if __name__ == "__main__":
    main()
