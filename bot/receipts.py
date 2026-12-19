"""One durable receipt slot for the single Telegram delivery worker."""

import asyncio
import json
import logging
import os
import tempfile
from pathlib import Path


def journal(owner):
    if os.getenv("NETSOR_MANAGED") == "1":
        root = Path("/var/lib/netsor-control/inbox")
    else:
        root = Path(os.getenv("NETSOR_RUNTIME_DIR", ".run"))
    folder = root / "receipts"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder / f"{owner}.json"


def sync_directory(path):
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def store(path, op, fields):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(json.dumps([op, fields], allow_nan=False).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            sync_directory(path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


async def confirm(rpc, owner, path, op, **fields):
    # Keep the in-memory copy too, including during local storage outages.
    saved = False
    while True:
        if not saved:
            try:
                store(path, op, fields)
                saved = True
            except OSError:
                logging.error("Cannot persist Telegram receipt")
        try:
            result = await rpc(owner, op, **fields)
            path.unlink(missing_ok=True)
            sync_directory(path)
            return result
        except Exception:
            logging.warning("Receipt pending, retrying without resending")
            await asyncio.sleep(2)


async def recover(rpc, owner, path):
    try:
        op, fields = json.loads(path.read_bytes())
    except FileNotFoundError:
        return
    if op not in ("ack", "graphic") or not isinstance(fields, dict):
        raise ValueError("Invalid receipt journal")
    await confirm(rpc, owner, path, op, **fields)
