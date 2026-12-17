"""Compare worker counts using identical, non-sensitive synthetic records."""

import asyncio
import base64
import json
import os
import random
import sqlite3
import tempfile
import time
from pathlib import Path

from bot.ipc import rpc


async def run(root):
    key = root / "key"
    key.write_bytes(os.urandom(32))
    db = root / "archive.db"
    os.environ.update(
        NETSOR_RUNTIME_DIR=str(root),
        NETSOR_OWNER_ID="1",
        NETSOR_DATABASE_PATH=str(db),
        NETSOR_MASTER_KEY_FILE=str(key),
        NETSOR_QUOTA_MIB="256",
    )
    engine = await asyncio.create_subprocess_exec(os.environ["NETSOR_ENGINE"])
    try:
        async with asyncio.timeout(45):
            while not (root / "engine.sock").exists():
                if engine.returncode is not None:
                    raise RuntimeError("engine startup failed")
                await asyncio.sleep(0.1)
        await rpc(1, "connect", origin="bench")
        await rpc(1, "enable")
        await rpc(1, "discover", origin="bench", chat=2, label="Synthetic")
        await rpc(1, "destination", chat=-123)
        expected = {}
        rng = random.Random(72)
        for mid in range(1, 5):
            data = rng.randbytes(262144) if mid % 2 else b"Test record\n" * 21845
            encoded = base64.b64encode(data).decode()
            row = await rpc(
                1,
                "save",
                chat=2,
                author=2,
                origin="bench",
                mid=mid,
                revision=1,
                data=encoded,
            )
            expected[row["id"]] = encoded
        start = time.monotonic()
        for mid in range(1, 5):
            await rpc(1, "deleted", origin="bench", chat=2, mid=mid)
        async with asyncio.timeout(600):
            while (await rpc(1, "status"))["pending"]:
                await asyncio.sleep(0.1)
        elapsed = time.monotonic() - start
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            size = conn.execute("SELECT sum(length(pgn)) FROM parts").fetchone()[0]
        for key, encoded in expected.items():
            if (await rpc(1, "restore", id=key))["data"] != encoded:
                raise RuntimeError("round trip failed")
        print(
            json.dumps(
                dict(
                    workers=os.environ["NETSOR_WORKERS"],
                    ecc=os.environ["NETSOR_ECC"],
                    compress=os.environ["NETSOR_COMPRESS"],
                    pgn_bytes=size,
                    verified_records=len(expected),
                    seconds=elapsed,
                    records_per_second=len(expected) / elapsed,
                )
            )
        )
    finally:
        if engine.returncode is None:
            engine.terminate()
        await engine.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(run(Path(folder)))
