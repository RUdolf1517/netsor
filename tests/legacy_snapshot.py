"""Run once under the previous release, then under the current release."""

import asyncio
import base64
import os
import sys
import tempfile
from pathlib import Path

from bot import recovery
from bot.ipc import rpc

DATA = "NETSOR • offline recovery 🗝".encode()


async def produce(root):
    key = root / "key"
    key.write_bytes(os.urandom(32))
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "db"
        os.environ.update(NETSOR_RUNTIME_DIR=work, NETSOR_DATABASE_PATH=str(source))
        engine = await asyncio.create_subprocess_exec(os.environ["NETSOR_ENGINE"])
        try:
            async with asyncio.timeout(90):
                while not (Path(work) / "engine.sock").exists():
                    if engine.returncode is not None:
                        raise RuntimeError("legacy engine stopped")
                    await asyncio.sleep(0.1)
                await rpc(1, "connect", origin="compat")
                await rpc(1, "enable")
                await rpc(1, "discover", origin="compat", chat=2, label="Fixture")
                await rpc(
                    1,
                    "save",
                    chat=2,
                    author=2,
                    mid=1,
                    revision=1,
                    origin="compat",
                    data=base64.b64encode(DATA).decode(),
                )
                await rpc(1, "deleted", origin="compat", chat=2, mid=1)
                while (await rpc(1, "status"))["pending"]:
                    await asyncio.sleep(0.2)
                recovery.backup(source, root / "snapshots", 1)
        finally:
            if engine.returncode is None:
                engine.terminate()
            await engine.wait()


def consume(root):
    (snapshot,) = (root / "snapshots").glob("snapshot-*")
    (entry,) = recovery.verify(snapshot)["records"]
    with tempfile.TemporaryDirectory() as work:
        os.environ["NETSOR_RUNTIME_DIR"] = work
        dest = Path(work) / "export"
        recovery.restore(snapshot, entry, dest)
        if dest.read_bytes() != DATA:
            raise RuntimeError("legacy record mismatch")


if __name__ == "__main__":
    root = Path(sys.argv[2])
    os.environ.update(NETSOR_OWNER_ID="1", NETSOR_MASTER_KEY_FILE=str(root / "key"))
    if sys.argv[1] == "produce":
        asyncio.run(produce(root))
    else:
        consume(root)
