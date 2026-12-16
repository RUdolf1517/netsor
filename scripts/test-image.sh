#!/bin/bash
# Smoke-test the non-root runtime with no network or production mounts.
set -euo pipefail
docker run --rm -i --read-only --network none --cap-drop ALL \
    --tmpfs /tmp:mode=1777,nosuid,nodev "${1:?image required}" python - <<'PY'
import asyncio
import base64
import os
import tempfile
from pathlib import Path
from bot.ipc import rpc
from bot.main import UPDATES

async def smoke():
    assert "business_message" in UPDATES and os.getuid()!=0
    assert not Path("/app/.env").exists()
    with tempfile.TemporaryDirectory() as d:
        key=Path(d)/"key"
        key.write_bytes(os.urandom(32))
        os.environ.update(NETSOR_RUNTIME_DIR=d,NETSOR_OWNER_ID="1",
            NETSOR_WORKERS="2",NETSOR_ECC="1",NETSOR_COMPRESS="1", NETSOR_MASTER_KEY_FILE=str(key),NETSOR_DATABASE_PATH=d+"/archive.db",
            NETSOR_SHACHOFEN_BIN="/usr/local/bin/shachofen")
        engine=await asyncio.create_subprocess_exec("netsor-engine")
        try:
            async with asyncio.timeout(45):
                while not Path(d,"engine.sock").exists():
                    assert engine.returncode is None
                    await asyncio.sleep(.1)
                assert (await rpc(1,"status"))["crypto"]
                await rpc(1,"connect",origin="synthetic")
                await rpc(1,"enable")
                await rpc(1,"discover",origin="synthetic",chat=2,label="Synthetic")
                data=base64.b64encode(b"NETSOR test").decode()
                entry=await rpc(1,"save",chat=2,author=2,mid=1,revision=1,
                                origin="synthetic",data=data)
                await rpc(1,"deleted",origin="synthetic",chat=2,mid=1)
                while (await rpc(1,"status"))["pending"]:
                    await asyncio.sleep(.25)
                assert (await rpc(1,"restore",id=entry["id"]))["data"]==data
                from bot import recovery
                snapshot=recovery.backup(Path(d)/"archive.db",Path(d)/"snapshots",2)
                assert recovery.verify(snapshot)["records"][entry["id"]]["ecc"]==1
                recovery.restore(snapshot,entry["id"],Path(d)/"offline")
                assert (Path(d)/"offline").read_bytes()==base64.b64decode(data)
                print("Container PGN round trip passed")
        finally:
            if engine.returncode is None:
                engine.terminate()
            await engine.wait()
asyncio.run(smoke())
PY
