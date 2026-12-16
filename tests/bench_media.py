"""Opt-in real codec benchmark. Run as python -m tests.bench_media from a checkout."""

import asyncio
import hashlib
import json
import os
import resource
import tempfile
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

from bot.ipc import rpc


async def benchmark(d):
    engine = await asyncio.create_subprocess_exec(
        os.getenv("NETSOR_ENGINE", "target/debug/netsor-engine")
    )
    try:
        for _ in range(250):
            try:
                await rpc(1, "status")
                break
            except (FileNotFoundError, ConnectionRefusedError):
                await asyncio.sleep(0.05)
        await rpc(1, "connect", origin="benchmark")
        await rpc(1, "enable")
        await rpc(1, "discover", origin="benchmark", chat=2, label="Synthetic")
        start = time.monotonic()
        with tempfile.TemporaryFile() as data:
            with zipfile.ZipFile(data, "w") as archive:
                with archive.open("media", "w") as media:
                    for _ in range(int(os.getenv("NETSOR_BENCH_MB", "45"))):
                        media.write(os.urandom(1_000_000))
            size = data.tell()
            data.seek(0)
            expected = hashlib.file_digest(data, "sha256").digest()
            data.seek(0)
            result = await rpc(
                1,
                "save",
                origin="benchmark",
                chat=2,
                author=2,
                media=True,
                mid=1,
                revision=1,
                size=size,
                upload=data,
            )
        await rpc(1, "destination", chat=-123)
        await rpc(1, "deleted", origin="benchmark", chat=2, mid=1)
        async with asyncio.timeout(10800):
            while (status := await rpc(1, "status"))["pending"]:
                if status["failed"]:
                    raise RuntimeError("codec failure")
                await asyncio.sleep(2)
        with tempfile.TemporaryFile() as out:
            await rpc(1, "restore", id=result["id"], stream=True, download=out)
            if hashlib.file_digest(out, "sha256").digest() != expected:
                raise RuntimeError("digest mismatch")
        elapsed = time.monotonic() - start
        print(
            json.dumps(
                {
                    "verified_archive_bytes": size,
                    "seconds": elapsed,
                    "bytes_per_second": size / elapsed,
                    "database_bytes": (d / "db").stat().st_size,
                }
            )
        )
    finally:
        if engine.returncode is None:
            engine.terminate()
        await engine.wait()
        print("client peak RSS KiB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        print(
            "child peak RSS KiB", resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        d = Path(folder)
        (d / "key").write_bytes(os.urandom(32))
        with patch.dict(
            os.environ,
            NETSOR_OWNER_ID="1",
            NETSOR_RUNTIME_DIR=folder,
            NETSOR_DATABASE_PATH=str(d / "db"),
            NETSOR_MASTER_KEY_FILE=str(d / "key"),
            NETSOR_SHACHOFEN_BIN=os.getenv(
                "NETSOR_SHACHOFEN_BIN",
                str(Path("target/shachofen/release/shachofen").resolve()),
            ),
        ):
            asyncio.run(benchmark(d))
