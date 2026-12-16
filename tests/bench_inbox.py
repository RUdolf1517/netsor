"""Non-CI workload for the real encrypted inbox, with ordered replay checks."""

import asyncio
import json
import os
import resource
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from bot.ipc import rpc


async def run(folder, count=100000):
    engine = await asyncio.create_subprocess_exec(os.environ["NETSOR_ENGINE"])
    try:
        async with asyncio.timeout(30):
            while True:
                try:
                    if (await rpc(1, "status"))["crypto"]:
                        break
                except (OSError, RuntimeError):
                    pass
                await asyncio.sleep(0.1)
        start = time.monotonic()
        latency = []
        high = 0
        for first in range(0, count, 100):
            sent = {}
            for uid in range(first, min(first + 100, count)):
                sent[uid] = time.monotonic()
                await rpc(
                    1, "inbox_put", update_id=uid, payload=json.dumps({"id": uid})
                )
            await rpc(1, "inbox_put", update_id=first, payload="duplicate")
            for uid in sent:
                if (uid - first) % 8 == 0:
                    rows = iter((await rpc(1, "inbox_read"))["events"])
                seq, payload = next(rows)
                if json.loads(payload)["id"] != uid:
                    raise RuntimeError("event order mismatch")
                await rpc(1, "inbox_done", seq=seq)
                latency.append(time.monotonic() - sent[uid])
            high = max(
                high, sum(p.stat().st_size for p in folder.glob("db*") if p.exists())
            )
        if (await rpc(1, "inbox_read"))["events"]:
            raise RuntimeError("unprocessed events")
        elapsed = time.monotonic() - start
        print(
            json.dumps(
                dict(
                    events=count,
                    seconds=elapsed,
                    events_per_second=count / elapsed,
                    p95_seconds=sorted(latency)[int(count * 0.95)],
                    peak_db_bytes=high,
                )
            )
        )
    finally:
        if engine.returncode is None:
            engine.terminate()
        await engine.wait()
        print(
            "engine peak RSS KiB",
            resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        (path / "key").write_bytes(os.urandom(32))
        with patch.dict(
            os.environ,
            NETSOR_OWNER_ID="1",
            NETSOR_RUNTIME_DIR=temp,
            NETSOR_DATABASE_PATH=str(path / "db"),
            NETSOR_MASTER_KEY_FILE=str(path / "key"),
            NETSOR_SHACHOFEN_BIN=os.getenv(
                "NETSOR_SHACHOFEN_BIN",
                str(Path("target/shachofen/release/shachofen").resolve()),
            ),
        ):
            asyncio.run(run(path, int(os.getenv("NETSOR_BENCH_EVENTS", "100000"))))
