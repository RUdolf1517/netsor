"""Local settings client. Telegram handlers must supply the actual sender ID."""

import asyncio
import json
import os
from pathlib import Path


class QuotaExceeded(Exception):
    pass


class StoragePressure(RuntimeError):
    """Retry without consuming the event's processing failure budget."""


async def request(*, upload=None, download=None, **fields) -> dict:
    if upload is not None:
        # Capture uses a private, seekable file. Reject bad frames before
        # requesting a write transaction or sending any attachment bytes.
        size = fields.get("size")
        if type(size) is not int or not 0 < size <= 46 * 1024 * 1024:
            raise ValueError("invalid upload length")
        start = upload.tell()
        actual = upload.seek(0, os.SEEK_END) - start
        upload.seek(start)
        if actual != size:
            raise ValueError("upload length mismatch")
    socket = Path(os.environ["NETSOR_RUNTIME_DIR"]) / "engine.sock"
    request = json.dumps(fields).encode()
    async with asyncio.timeout(
        10810 if fields.get("op") in ("dialog", "restore", "next") else 60
    ):
        reader, writer = await asyncio.open_unix_connection(socket, limit=66000000)
        try:
            writer.write(request + b"\n")
            await writer.drain()
            result = json.loads(await reader.readline())
            if upload is not None and result.get("ready"):
                remaining = size
                while remaining:
                    chunk = upload.read(min(65536, remaining))
                    if not chunk:
                        raise ValueError("truncated upload")
                    remaining -= len(chunk)
                    writer.write(chunk)
                    await writer.drain()
                result = json.loads(await reader.readline())
            if download is not None and "size" in result:
                remaining = result["size"]
                if not 0 < remaining <= 46 * 1024 * 1024:
                    raise ValueError("invalid archive length")
                while remaining:
                    chunk = await reader.readexactly(min(remaining, 65536))
                    download.write(chunk)
                    remaining -= len(chunk)
                download.seek(0)
        finally:
            writer.close()
            await writer.wait_closed()
    match result.get("error"):
        case "quota":
            raise QuotaExceeded
        case "capacity":
            raise StoragePressure("engine storage pressure")
        case "version":
            raise RuntimeError("unsupported RPC version")
        case "limited":
            raise BlockingIOError("restore request limit")
        case "denied":
            raise PermissionError("owner required")
        case "invalid":
            raise ValueError("invalid setting")
        case None:
            return result
        case _:
            raise RuntimeError("engine error")


async def settings(user_id, change=None):
    return await request(user_id=user_id, set=change)


async def rpc(user_id, op, **kwargs):
    return await request(user_id=user_id, op=op, version=2, **kwargs)


if __name__ == "__main__":
    print(asyncio.run(settings(int(os.environ["NETSOR_OWNER_ID"]))))
