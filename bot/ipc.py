"""Local settings client. Telegram handlers must supply the actual sender ID."""

import asyncio
import json
import os
from pathlib import Path


class QuotaExceeded(Exception):
    pass


async def request(**fields) -> dict:
    socket = Path(os.environ["NETSOR_RUNTIME_DIR"]) / "engine.sock"
    request = json.dumps(fields).encode()
    async with asyncio.timeout(
        10810 if fields.get("op") in ("dialog", "restore") else 60
    ):
        reader, writer = await asyncio.open_unix_connection(socket, limit=66000000)
        try:
            writer.write(request + b"\n")
            await writer.drain()
            result = json.loads(await reader.readline())
        finally:
            writer.close()
            await writer.wait_closed()
    match result.get("error"):
        case "quota":
            raise QuotaExceeded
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
    return await request(user_id=user_id, op=op, **kwargs)


if __name__ == "__main__":
    print(asyncio.run(settings(int(os.environ["NETSOR_OWNER_ID"]))))
