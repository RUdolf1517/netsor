"""Deterministic fault injection with disposable SQLite and synthetic events."""

import asyncio
import base64
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot.ipc import StoragePressure, rpc


class Resilience(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / "archive.db"
        key = self.root / "key"
        key.write_bytes(os.urandom(32))
        codec = self.root / "synthetic-codec"
        # This test double only simulates the CLI lifecycle and failure windows.
        codec.write_text("""#!/bin/sh
set -eu
if [ "$1" = --version ]; then echo 'experimental v2'; exit; fi
root=$(dirname "$0")
touch "$root/$1.started"
while [ -f "$root/$1.wait" ]; do sleep 0.02; done
cp in out
""")
        codec.chmod(0o700)
        self.enterContext(
            patch.dict(
                os.environ,
                NETSOR_OWNER_ID="1",
                NETSOR_RUNTIME_DIR=str(self.root),
                NETSOR_DATABASE_PATH=str(self.db),
                NETSOR_MASTER_KEY_FILE=str(key),
                NETSOR_SHACHOFEN_BIN=str(codec),
                NETSOR_MIN_FREE_MIB="0",
            )
        )
        self.src = dict(chat=2, author=2, origin="fake", mid=1, revision=10)
        self.data = base64.b64encode(b"synthetic").decode()
        await self.boot()
        await rpc(1, "connect", origin="fake")
        await rpc(1, "enable")
        await rpc(1, "destination", chat=-7)
        await rpc(1, "discover", chat=2, origin="fake", label="test")

    async def boot(self):
        self.proc = await asyncio.create_subprocess_exec("target/debug/netsor-engine")
        self.addAsyncCleanup(self.stop)
        for _ in range(250):
            self.assertIsNone(self.proc.returncode)
            try:
                if (await rpc(1, "status"))["crypto"]:
                    return
            except (OSError, RuntimeError):
                pass
            await asyncio.sleep(0.02)
        self.fail("engine startup timeout")

    async def stop(self):
        for path in self.root.glob("*.wait"):
            path.unlink(missing_ok=True)
        if self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()

    async def wait_for(self, marker):
        async with asyncio.timeout(12):
            while not (self.root / marker).exists():
                await asyncio.sleep(0.02)

    async def ready(self):
        async with asyncio.timeout(12):
            while (await rpc(1, "status"))["pending"]:
                await asyncio.sleep(0.05)

    async def test_crash_and_ambiguous_delivery(self):
        gate = self.root / "encode.wait"
        gate.touch()
        entry = (await rpc(1, "save", **self.src, data=self.data))["id"]
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.wait_for("encode.started")
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE entries SET created=strftime('%s','now')-1000")
        self.assertTrue((await rpc(1, "metrics"))["stalled"])
        self.assertNotIn("id", await rpc(1, "next"))
        self.proc.kill()
        await self.proc.wait()
        gate.unlink()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE entries SET retry=0")
        await self.boot()
        await self.ready()
        self.assertEqual((await rpc(1, "next"))["id"], entry)
        await self.stop()
        await self.boot()
        self.assertEqual((await rpc(1, "uncertain"))["ids"], [entry])
        self.assertNotIn("id", await rpc(1, "next"))
        await rpc(1, "retry", id=entry)
        self.assertEqual((await rpc(1, "next"))["id"], entry)
        await rpc(1, "ack", id=entry, n=0, mid=55)
        self.assertNotIn("id", await rpc(1, "next"))

    async def test_revocation_and_expiry_during_decode(self):
        entry = (await rpc(1, "save", **self.src, data=self.data))["id"]
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        await rpc(1, "grant", chat=2, target=3, on=True)
        for uid in (3, 1):
            (self.root / "decode.started").unlink(missing_ok=True)
            gate = self.root / "decode.wait"
            gate.touch()
            task = asyncio.create_task(rpc(uid, "restore", id=entry))
            await self.wait_for("decode.started")
            if uid == 3:
                await rpc(1, "grant", chat=2, target=3, on=False)
            else:
                with sqlite3.connect(self.db) as db:
                    db.execute("UPDATE entries SET created=0")
            gate.unlink()
            with self.assertRaises(PermissionError):
                await asyncio.wait_for(task, 5)

    async def test_backpressure_and_redelivery(self):
        await rpc(1, "inbox_put", update_id=10, payload="synthetic")
        await self.stop()
        os.environ["NETSOR_MIN_FREE_MIB"] = "99999999999"
        await self.boot()
        with self.assertRaises(StoragePressure):
            await rpc(1, "save", **self.src, data=self.data)
        self.assertEqual((await rpc(1, "status"))["count"], 0)
        self.assertEqual(len((await rpc(1, "inbox_read"))["events"]), 1)
        await self.stop()
        os.environ["NETSOR_MIN_FREE_MIB"] = "0"
        await self.boot()
        for expected in [1, 0]:
            saved = await rpc(1, "save", **self.src, data=self.data)
            self.assertEqual(saved["added"], expected)
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        self.assertEqual((await rpc(1, "status"))["count"], 1)

    async def test_delete_while_upload_is_open(self):
        reader, writer = await asyncio.open_unix_connection(self.root / "engine.sock")
        frame = dict(user_id=1, op="save", size=3, **self.src)
        try:
            writer.write(json.dumps(frame).encode() + b"\n")
            self.assertTrue(json.loads(await reader.readline())["ready"])
            deletion = asyncio.create_task(
                rpc(1, "deleted", origin="fake", chat=2, mid=1)
            )
            await asyncio.sleep(0.05)
            writer.write(b"abc")
            entry = json.loads(await reader.readline())["id"]
            await deletion
            rows = (await rpc(1, "list", event="deleted"))["rows"]
            self.assertEqual([row[0] for row in rows], [entry])
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_upgrade_snapshot_and_rollback(self):
        from contextlib import closing

        await rpc(1, "inbox_put", update_id=12, payload="kept")
        await self.stop()
        snapshot = self.root / "previous.db"
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                DROP TRIGGER record_throughput;
                DROP TABLE throughput;
                DROP INDEX entries_pending_age;
                DELETE FROM _sqlx_migrations WHERE version=11;
            """)
            with closing(sqlite3.connect(snapshot)) as previous:
                db.backup(previous)
        await self.boot()
        self.assertEqual((await rpc(1, "metrics"))["inbox"], 1)
        await rpc(1, "inbox_put", update_id=13, payload="after upgrade")
        await self.stop()
        with (
            closing(sqlite3.connect(snapshot)) as src,
            closing(sqlite3.connect(self.db)) as db,
        ):
            src.backup(db)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                db.execute(
                    "SELECT max(version) FROM _sqlx_migrations WHERE version<=11"
                ).fetchone()[0],
                10,
            )
        await self.boot()
        self.assertEqual((await rpc(1, "inbox_read"))["events"], [[1, "kept"]])

    async def test_deletion_retry_after_restart(self):
        from unittest.mock import AsyncMock

        from aiogram.types import Update

        from bot.main import process
        from bot.menu import menu

        await rpc(1, "save", **self.src, data=self.data)
        event = dict(
            deleted_business_messages=dict(
                business_connection_id="fake",
                chat=dict(type="private", id=2),
                message_ids=[1],
            )
        )
        payload = json.dumps(dict(update_id=77, **event))
        await rpc(1, "inbox_put", update_id=77, payload=payload)
        [[seq, _]] = (await rpc(1, "inbox_read"))["events"]
        for i in range(5):
            self.assertEqual((await rpc(1, "inbox_error", seq=seq))["failed"], i == 4)
        await self.stop()
        await self.boot()
        with self.assertRaises(PermissionError):
            await rpc(2, "inbox_retry_deletion", seq=seq)
        await rpc(1, "inbox_put", update_id=78, payload="later")
        bot = AsyncMock()
        await menu(bot, 1, 1, "inbox")
        button = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][
            0
        ]
        self.assertEqual(button.callback_data, f"ask:retrydelete:{seq}")
        await menu(bot, 1, 1, button.callback_data)
        confirm = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][
            0
        ]
        await menu(bot, 1, 1, confirm.callback_data)
        self.assertFalse((await rpc(1, "inbox_retry_deletion", seq=seq))["queued"])
        await rpc(1, "inbox_put", update_id=77, payload=payload)
        rows = (await rpc(1, "inbox_read"))["events"]
        self.assertEqual([r[1] for r in rows], ["later", payload])
        await process(bot, 1, Update.model_validate_json(rows[1][1]))
        self.assertEqual((await rpc(1, "status"))["count"], 1)

    async def test_no_replay_of_controls_or_expired_events(self):
        for uid in [10, 11]:
            data = dict(update_id=uid, deleted_business_messages={"message_ids": [3]})
            if uid == 10:
                data["callback_query"] = {"data": "control"}
            await rpc(1, "inbox_put", update_id=uid, payload=json.dumps(data))
            [[seq, _]] = (await rpc(1, "inbox_read"))["events"]
            await rpc(1, "inbox_error", seq=seq, permanent=True)
            with sqlite3.connect(self.db) as db:
                raw = db.execute(
                    "SELECT payload FROM inbox WHERE seq=?", (seq,)
                ).fetchone()[0]
                if uid == 10:
                    self.assertIsNone(raw)
                else:
                    self.assertNotIn(b"message_ids", raw)
                    db.execute("UPDATE inbox SET created=0 WHERE seq=?", (seq,))
            self.assertFalse((await rpc(1, "inbox_retry_deletion", seq=seq))["queued"])
        self.assertEqual((await rpc(1, "inbox_status"))["deletions"], [])
