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
if [ "$1" = --version ]; then
    case "$0" in
        */netsor-v2) echo 'netsor-v2 1' ;;
        *) echo 'experimental v2' ;;
    esac
    exit
fi
root=$(dirname "$0")
touch "$root/$1.started"
while [ -f "$root/$1.wait" ]; do sleep 0.02; done
case "$1" in
    encode) { printf '[Shachofen '; cat in; } > out ;;
    decode) tail -c +12 in > out ;;
    pack) printf 'NSV2\\000test' > out ;;
    *) exit 1 ;;
esac
""")
        codec.chmod(0o700)
        (self.root / "netsor-v2").symlink_to(codec)
        self.enterContext(
            patch.dict(
                os.environ,
                NETSOR_OWNER_ID="1",
                NETSOR_RUNTIME_DIR=str(self.root),
                NETSOR_DATABASE_PATH=str(self.db),
                NETSOR_MASTER_KEY_FILE=str(key),
                NETSOR_SHACHOFEN_BIN=str(codec),
                NETSOR_COMPACT="0",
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

    async def test_render_failure_isolated_until_manual_retry(self):
        for mid in (1, 2):
            await rpc(1, "save", **dict(self.src, mid=mid), data=self.data)
            await rpc(1, "deleted", origin="fake", chat=2, mid=mid)
            await self.ready()
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        key, original = db.execute(
            "SELECT entry,pgn FROM parts ORDER BY rowid LIMIT 1"
        ).fetchone()
        with db:
            db.execute("UPDATE parts SET pgn=? WHERE entry=?", (b"NSV2\0broken", key))
        self.assertNotIn("id", await rpc(1, "next"))
        other = await rpc(1, "next")
        self.assertNotEqual(other["id"], key)
        await self.ack(other, 55)
        for _ in range(2):
            with db:
                db.execute("UPDATE parts SET render_due=0")
            self.assertNotIn("id", await rpc(1, "next"))
        await self.stop()
        await self.boot()
        self.assertEqual((await rpc(1, "uncertain"))["render"], [key])
        with db:
            db.execute("UPDATE parts SET pgn=? WHERE entry=?", (original, key))
        await rpc(1, "retry_render", id=key)
        self.assertEqual((await rpc(1, "next"))["id"], key)

    async def test_failed_edit_preserves_predecessor(self):
        from unittest.mock import AsyncMock

        from aiogram.types import Message

        from bot.records import capture

        key = (await rpc(1, "save", **self.src, data=self.data))["id"]
        msg = Message.model_validate({
            "business_connection_id": "fake",
            "chat": dict(id=2, type="private", first_name="Synthetic"),
            "from": dict(id=2, is_bot=False, first_name="Synthetic"),
            "message_id": 1,
            "date": 1740000000,
            "document": dict(file_id="file", file_unique_id="unique", file_size=20),
        })
        bot = AsyncMock()
        bot.download.side_effect = OSError
        with self.assertRaises(OSError):
            await capture(bot, 1, msg, True, 11)
        await self.ready()
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        self.assertFalse((await rpc(1, "list", event="deleted"))["rows"])
        self.assertEqual((await rpc(1, "list", event="edited"))["rows"][0][0], key)
        self.assertTrue((await rpc(1, "mark", id=key))["missing_edit"])
        self.assertEqual((await rpc(1, "restore", id=key))["data"], self.data)
        await rpc(1, "save", **dict(self.src, revision=11), edited=True, data=self.data)
        self.assertFalse((await rpc(1, "mark", id=key))["missing_edit"])

    async def test_edited_incoming_versions_and_deletion(self):
        from bot.ipc import settings

        await settings(1, ("deletions", 0))
        for rev in (10, 11, 12, 12):
            await rpc(
                1,
                "save",
                **dict(self.src, revision=rev),
                edited=rev > 10,
                data=base64.b64encode(str(rev).encode()).decode(),
            )
        await self.ready()
        versions = (await rpc(1, "list", event="edited"))["rows"]
        self.assertEqual(len(versions), 3)
        for row, rev in zip(versions, (12, 11, 10), strict=True):
            result = await rpc(1, "restore", id=row[0])
            self.assertEqual(base64.b64decode(result["data"]), str(rev).encode())
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        self.assertFalse((await rpc(1, "list", event="deleted"))["rows"])
        await settings(1, ("edits", 0))
        await settings(1, ("deletions", 1))
        for rev in (13, 14):
            await rpc(
                1,
                "save",
                **dict(self.src, revision=rev, mid=2),
                edited=rev == 14,
                data=self.data,
            )
        self.assertEqual(len((await rpc(1, "list"))["rows"]), 3)
        await rpc(1, "deleted", origin="fake", chat=2, mid=2)
        self.assertEqual(len((await rpc(1, "list", event="deleted"))["rows"]), 1)

    async def test_deleted_business_attachments(self):
        from unittest.mock import AsyncMock

        from aiogram.types import Update

        from bot.main import process
        from bot.records import restore

        bot = AsyncMock()
        content = b"exact fixture bytes"

        async def download(file, destination, **kwargs):
            destination.write(content)

        bot.download.side_effect = download
        for mid, (kind, attrs) in enumerate(
            (
                ("photo", {"width": 64, "height": 64}),
                ("voice", {"duration": 3}),
                ("video_note", {"duration": 3, "length": 64}),
                ("document", {"file_name": "report.pdf"}),
            ),
            1,
        ):
            item = dict(
                file_id="file", file_unique_id="unique", file_size=len(content), **attrs
            )
            chat = dict(id=2, type="private", first_name="Synthetic")
            msg = dict(
                business_connection_id="fake",
                chat=chat,
                message_id=mid,
                date=1740000000,
            )
            msg["from"] = dict(id=2, is_bot=False, first_name="Synthetic")
            msg[kind] = [item] if kind == "photo" else item
            await process(
                bot, 1, Update.model_validate(dict(update_id=mid, business_message=msg))
            )
            deleted = dict(business_connection_id="fake", chat=chat, message_ids=[mid])
            await process(
                bot,
                1,
                Update.model_validate(
                    dict(update_id=mid + 10, deleted_business_messages=deleted)
                ),
            )
            await self.ready()
            entry = (await rpc(1, "list", media=True))["rows"][0][0]

            async def deliver(uid, attachment, protect_content):
                self.assertEqual(uid, 1)
                self.assertTrue(protect_content)
                self.assertEqual(
                    b"".join([part async for part in attachment.read(bot)]), content
                )

            sender = getattr(bot, "send_" + kind)
            sender.side_effect = deliver
            await restore(bot, 1, entry)
            sender.assert_awaited_once()

    async def ack(self, job, mid):
        fields = {k: job[k] for k in ("id", "n", "chat", "attempt")}
        return (await rpc(1, "ack", mid=mid, **fields))["accepted"]

    async def test_live_retry_and_duplicate_receipts(self):
        entry = (await rpc(1, "save", **self.src, data=self.data))["id"]
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        job = await rpc(1, "next")
        await rpc(1, "retry", id=entry)
        self.assertEqual((await rpc(1, "uncertain"))["ids"], [])
        self.assertNotIn("id", await rpc(1, "next"))
        self.assertTrue(await self.ack(job, 80))
        self.assertFalse(await self.ack(job, 80))
        for _ in range(2):
            await rpc(1, "graphic", id=entry, chat=-7, mid=81)
        self.assertEqual((await rpc(1, "cleanup"))["rows"], [])

    async def test_erase_during_delivery(self):
        entry = (await rpc(1, "save", **self.src, data=self.data))["id"]
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        job = await rpc(1, "next")
        await rpc(1, "erase", id=entry)
        for _ in range(2):
            self.assertFalse(await self.ack(job, 90))
            await rpc(1, "graphic", id=entry, chat=-7, mid=91)
        self.assertEqual((await rpc(1, "cleanup"))["rows"], [[-7, 90], [-7, 91]])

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
        old = await rpc(1, "next")
        self.assertEqual(old["id"], entry)
        await self.stop()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE parts SET active_until=unixepoch()-1")
        await self.boot()
        self.assertEqual((await rpc(1, "uncertain"))["ids"], [entry])
        self.assertNotIn("id", await rpc(1, "next"))
        # A rate limit on another part must not replay the interrupted send.
        with sqlite3.connect(self.db) as db:
            db.execute(
                "INSERT INTO parts(entry,n,pgn,state,dest) "
                "SELECT entry,1,pgn,1,dest FROM parts WHERE entry=? AND n=0",
                (entry,),
            )
        await rpc(1, "retry", id=entry, n=1)
        part = await rpc(1, "next")
        self.assertEqual(part["n"], 1)
        await rpc(1, "retry", id=entry, n=1, attempt=part["attempt"])
        self.assertTrue(await self.ack(await rpc(1, "next"), 56))
        self.assertNotIn("id", await rpc(1, "next"))
        self.assertEqual((await rpc(1, "uncertain"))["ids"], [entry])
        await rpc(1, "retry", id=entry)
        job = await rpc(1, "next")
        self.assertEqual(job["id"], entry)
        self.assertFalse(await self.ack(old, 54))
        self.assertTrue(await self.ack(job, 55))
        self.assertEqual((await rpc(1, "cleanup"))["rows"], [[-7, 54]])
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

    async def test_worker_releases_claim_after_storage_recovers(self):
        with sqlite3.connect(self.db) as db:
            db.execute("""
                CREATE TRIGGER block_release BEFORE UPDATE OF encoding ON entries
                WHEN old.encoding=1 AND new.encoding=0
                BEGIN SELECT RAISE(ABORT,'simulated pressure'); END
            """)
        await rpc(1, "save", **self.src, data=self.data)
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        with sqlite3.connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT encoding FROM entries").fetchone(), (1,)
            )
            db.execute("DROP TRIGGER block_release")
        async with asyncio.timeout(10):
            while True:
                with sqlite3.connect(self.db) as db:
                    if db.execute("SELECT encoding FROM entries").fetchone() == (0,):
                        break
                await asyncio.sleep(0.1)

    async def test_restart_clears_only_engine_codec_scratch(self):
        await self.stop()
        stale = self.root / "engine-scratch" / "codec-interrupted"
        stale.mkdir()
        (stale / "key").write_bytes(os.urandom(32))
        other = self.root / "codec-offline"
        other.mkdir()
        await self.boot()
        self.assertFalse(stale.exists())
        self.assertTrue(other.is_dir())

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

    async def test_disconnected_upload_rolls_back(self):
        reader, writer = await asyncio.open_unix_connection(self.root / "engine.sock")
        frame = dict(user_id=1, op="save", size=4_000_000, **self.src)
        writer.write(json.dumps(frame).encode() + b"\n")
        self.assertTrue(json.loads(await reader.readline())["ready"])
        writer.write(b"a" * 3_200_000)
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        # The next write must wait for the interrupted transaction to finish.
        await rpc(1, "inbox_put", update_id=999, payload="fence")
        with sqlite3.connect(self.db) as db:
            for table in ("entries", "chunks", "parts"):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0
                )
        self.assertEqual((await rpc(1, "save", **self.src, data=self.data))["added"], 1)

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

    async def test_private_catalog_grant_expiry_and_erase(self):
        from bot.ipc import settings

        await settings(1, ("opt_in", 1))
        await rpc(1, "discover", chat=7, origin="fake")
        self.assertFalse(
            (await rpc(1, "check", chat=7, author=7, origin="fake"))["allowed"]
        )
        await rpc(1, "source", chat=7, on=True)
        self.assertTrue(
            (await rpc(1, "check", chat=7, author=7, origin="fake"))["allowed"]
        )
        await settings(1, ("search", 1))
        entry = (
            await rpc(1, "save", **self.src, data=self.data, index="КлючЁвое Фото.pdf")
        )["id"]
        self.assertFalse((await rpc(1, "search", query="фото"))["rows"])
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        await rpc(1, "grant", target=3, chat=2, hours=1, on=True)
        await rpc(3, "mark", id=entry, tag="Личная", favorite=True)
        self.assertEqual((await rpc(3, "search", query="ключё"))["rows"], [entry])
        self.assertEqual((await rpc(3, "search", query="личная"))["rows"], [entry])
        self.assertFalse((await rpc(1, "search", query="личная"))["rows"])
        self.assertEqual((await rpc(3, "list", favorite=True))["rows"][0][0], entry)
        self.assertFalse((await rpc(1, "list", favorite=True))["rows"])
        with sqlite3.connect(self.db) as db:
            self.assertNotIn(
                "Фото".encode(), db.execute("select data from searchable").fetchone()[0]
            )
            db.execute("update grants set expires=0")
        self.assertFalse((await rpc(3, "search", query="ключё"))["rows"])
        with self.assertRaises(PermissionError):
            await rpc(3, "mark", id=entry)
        with self.assertRaises(PermissionError):
            await rpc(3, "restore", id=entry)
        self.assertEqual((await rpc(3, "erase_mine"))["removed"], 0)
        self.assertEqual((await rpc(2, "erase_mine"))["removed"], 1)
        with sqlite3.connect(self.db) as db:
            for table in ("marks", "searchable", "parts", "entries"):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0
                )

    async def test_erasure_and_snapshot_lifetime(self):
        from bot import recovery

        self.enterContext(
            patch.dict(os.environ, NETSOR_ENGINE="target/debug/netsor-engine")
        )
        entry = (await rpc(1, "save", **self.src, data=self.data))["id"]
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        root = self.root / "backups"
        previous = recovery.backup(self.db, root, 1)
        await rpc(2, "consent", chat=2, on=False)
        await rpc(2, "erase_mine")
        self.assertFalse(
            (await rpc(1, "check", chat=2, author=2, origin="fake"))["allowed"]
        )
        self.assertIn(entry, recovery.verify(previous)["records"])
        current = recovery.backup(self.db, root, 1)
        self.assertFalse(previous.exists())
        self.assertNotIn(entry, recovery.verify(current)["records"])

    async def test_chat_days_and_live_permissions(self):
        await rpc(1, "chat_days", chat=2, days=1)
        entry = (await rpc(1, "save", **self.src, data=self.data))["id"]
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE entries SET created=created-90000")
        self.assertFalse((await rpc(1, "list"))["rows"])
        self.assertNotIn("id", await rpc(1, "next"))
        with self.assertRaises(PermissionError):
            await rpc(1, "restore", id=entry)

    async def test_shared_blocks_and_key_rotation(self):
        import io

        from bot import recovery
        from bot.ipc import settings

        self.enterContext(
            patch.dict(
                os.environ, NETSOR_DEDUP="1", NETSOR_ENGINE="target/debug/netsor-engine"
            )
        )
        await self.stop()
        await self.boot()
        await settings(1, ("dialog", 1))
        data = os.urandom(90000)
        for mid in (1, 2):
            await rpc(
                1,
                "save",
                **dict(self.src, mid=mid),
                size=len(data),
                upload=io.BytesIO(data),
                media=True,
            )
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM blocks").fetchone()[0], 1)
        await rpc(1, "pin_set", code="827314")
        await rpc(1, "inbox_put", update_id=5, payload="synthetic event")
        snapshot = recovery.backup(self.db, self.root / "snapshots", 2)
        new = self.root / "new.key"
        new.write_bytes(os.urandom(32))
        new.chmod(0o600)
        dest = self.root / "fresh"
        with patch.object(recovery, "engine", wraps=recovery.engine) as invoke:
            original = invoke._mock_wraps

            def interrupt(action, *args, **kw):
                result = original(action, *args, **kw)
                if action == "rotate":
                    raise InterruptedError
                return result

            invoke.side_effect = interrupt
            with self.assertRaises(InterruptedError):
                recovery.rotate(snapshot, dest, new)
        rotated = recovery.rotate(snapshot, dest, new)
        recovery.verify(snapshot)
        await self.stop()
        os.environ.update(
            NETSOR_MASTER_KEY_FILE=str(new), NETSOR_DATABASE_PATH=str(rotated)
        )
        await self.boot()
        self.assertTrue((await rpc(1, "pin_verify", code="827314"))["ok"])
        self.assertEqual(
            (await rpc(1, "inbox_read"))["events"][0][1], "synthetic event"
        )
        self.assertEqual((await rpc(1, "label", chat=2))["label"], "test")
        stream = io.BytesIO()
        record = await rpc(1, "dialog", chat=2, after=0, download=stream)
        self.assertEqual(stream.getvalue(), data)
        await rpc(1, "erase", id=record["id"])
        stream = io.BytesIO()
        await rpc(1, "dialog", chat=2, after=0, download=stream)
        self.assertEqual(stream.getvalue(), data)
        await rpc(2, "erase_mine")
        with sqlite3.connect(rotated) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM blocks").fetchone()[0], 0)

    async def test_album_retry_and_timeline_boundaries(self):
        import io

        from bot.ipc import settings

        await settings(1, ("dialog", 1))
        keys = []
        for mid, rev, group in (
            (7, 1, "a"),
            (7, 2, "a"),
            (8, 3, "a"),
            (9, 4, "b"),
            (10, 5, "a"),
            (6, 6, "a"),
        ):
            item = await rpc(
                1,
                "save",
                **dict(self.src, mid=mid, revision=rev),
                album=group,
                data=self.data,
            )
            keys.append(item["id"])
        for mid in (7, 8, 9, 6):
            await rpc(1, "deleted", origin="fake", chat=2, mid=mid)
        await self.ready()
        self.assertTrue((await rpc(1, "mark", id=keys[1]))["album"])

        async def collect(scope):
            cursor = 0
            found = []
            while True:
                result = await rpc(
                    1,
                    "dialog",
                    chat=2,
                    reference=keys[1],
                    scope=scope,
                    after=cursor,
                    download=io.BytesIO(),
                )
                if "id" not in result:
                    break
                cursor = result["after"]
                found.append(result["id"])
            return found

        self.assertEqual(await collect("album"), [keys[5], *keys[1:3]])
        self.assertEqual(await collect("timeline"), keys[:2])
        await rpc(2, "erase", id=keys[0])
        with self.assertRaises(PermissionError):
            await rpc(1, "dialog", chat=2, verify=keys[:2])
        with self.assertRaises(PermissionError):
            await rpc(2, "dialog", chat=2, reference=keys[1], scope="album")

    async def test_long_outage_and_claim_boundary(self):
        for uid in (901, 902):
            await rpc(1, "inbox_put", update_id=uid, payload="synthetic")
        [first, second] = (await rpc(1, "inbox_read"))["events"]
        await rpc(1, "inbox_claim", seq=first[0])
        await self.stop()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE inbox SET created=created-43200")
        await self.boot()
        for uid in (901, 902):
            await rpc(1, "inbox_put", update_id=uid, payload="duplicate")
        self.assertFalse((await rpc(1, "inbox_claim", seq=first[0]))["claimed"])
        self.assertEqual((await rpc(1, "inbox_read"))["events"], [second])

    async def test_erased_successor_never_relabels_prior_edits(self):
        for mid, count in [(1, 2), (2, 3), (3, 2)]:
            for n in range(count):
                record = await rpc(
                    1, "save", **dict(self.src, mid=mid, revision=10+n),
                    edited=n > 0, data=self.data,
                )
            if mid != 3:
                await rpc(1, "erase", id=record["id"])
            await rpc(1, "deleted", origin="fake", chat=2, mid=mid)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT mid,revision FROM entries WHERE event='deleted'").fetchall(),
                [(3, 11)],
            )
            self.assertEqual(db.execute("SELECT sum(superseded) FROM entries").fetchone(), (4,))

    async def test_dialog_receipt_survives_midnight_deletion(self):
        import io
        import time

        from bot.ipc import settings

        await settings(1, ("dialog", 1))
        key = (await rpc(1, "save", **self.src, data=self.data))["id"]
        midnight = int(time.time()) // 86400 * 86400
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE entries SET received_at=?,created=?", (midnight-1, midnight-1))
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        for start, expected in [(midnight-86400, key), (midnight, None)]:
            row = await rpc(1, "dialog", chat=2, start=start, end=start+86400, download=io.BytesIO())
            self.assertEqual(row.get("id"), expected)

    async def test_missing_publication_helper(self):
        await rpc(1, "save", **self.src, data=self.data)
        await rpc(1, "deleted", origin="fake", chat=2, mid=1)
        await self.ready()
        helper = self.root / "netsor-v2"
        helper.unlink()
        for missing in (True, False):
            if not missing:
                helper.write_text("not executable")
            self.assertFalse((await rpc(1, "metrics"))["codec"])
            self.assertTrue((await rpc(1, "alarm"))["attention"])
            for _ in range(3):
                self.assertNotIn("id", await rpc(1, "next"))
        await self.stop()
        for compact in ("0", "1"):
            for missing in (False, True):
                if missing:
                    helper.unlink()
                else:
                    helper.write_text("not executable")
                proc = await asyncio.create_subprocess_exec(
                    "target/debug/netsor-engine", env=dict(os.environ, NETSOR_COMPACT=compact),
                    stderr=asyncio.subprocess.PIPE,
                )
                _, error = await asyncio.wait_for(proc.communicate(), 5)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(b"netsor-v2", error)
        helper.symlink_to(self.root / "synthetic-codec")
        await self.boot()
        self.assertTrue((await rpc(1, "metrics"))["codec"])
        self.assertIn("id", await rpc(1, "next"))

    @staticmethod
    def private_command(uid, actor, text):
        return json.dumps({
            "update_id": uid,
            "message": {
                "message_id": uid, "date": 1740000000, "text": text,
                "chat": {"type": "private", "id": actor},
                "from": {"id": actor, "first_name": "A", "is_bot": False},
            },
        })

    async def test_unreadable_row_keeps_prefix_and_blocks_unknown_barrier(self):
        for uid in range(1, 4):
            await rpc(1, "inbox_put", update_id=uid, payload=self.private_command(uid, 1, "/help"))
        with sqlite3.connect(self.db) as db:
            seq, original = db.execute("SELECT seq,payload FROM inbox WHERE uid=2").fetchone()
            db.execute("UPDATE inbox SET payload=x'11' WHERE uid=2")
        result = await rpc(1, "inbox_read")
        self.assertEqual(result["blocked"], seq)
        self.assertEqual(len(result["events"]), 1)
        claimed = result["events"][0][0]
        self.assertTrue((await rpc(1, "inbox_claim", seq=claimed))["claimed"])
        await self.stop()
        await self.boot()
        self.assertEqual((await rpc(1, "inbox_status"))["blocked"], seq)
        self.assertFalse((await rpc(1, "inbox_read"))["events"])
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE inbox SET payload=? WHERE uid=2", (original,))
        self.assertEqual(len((await rpc(1, "inbox_read"))["events"]), 2)
        await rpc(1, "inbox_done", seq=seq)
        self.assertIsNone((await rpc(1, "inbox_status"))["blocked"])
        self.assertFalse((await rpc(1, "inbox_claim", seq=claimed))["claimed"])

    async def test_priority_beyond_window_and_claim_restart(self):
        from unittest.mock import AsyncMock

        from bot import inbox

        for uid in range(1, 18):
            await rpc(1, "inbox_put", update_id=uid, payload=self.private_command(uid, 1, "/help"))
        for uid, actor, text in [(18,1,"/inbox"), (19,2,"/stop"), (20,1,"/health"), (21,1,"/server")]:
            await rpc(1, "inbox_put", update_id=uid, payload=self.private_command(uid, actor, text))
        self.assertFalse((await rpc(1, "check", chat=2, author=2, origin="fake"))["allowed"])
        regular = await inbox.read_work(1)
        self.assertEqual(len(regular), 8)
        urgent = await inbox.read_work(1, priority=True)
        self.assertEqual([w.original.update_id for w in urgent], [18,19,20,21])
        await rpc(1, "inbox_claim", seq=urgent[0].update_id)
        await self.stop()
        await self.boot()
        handle = AsyncMock()
        for work in await inbox.read_work(1, priority=True):
            await inbox.dispatch_work(None, 1, handle, work)
        self.assertEqual([c.args[2].update_id for c in handle.await_args_list], [19,20,21])
        self.assertEqual(len(await inbox.read_work(1)), 8)

    async def test_quota_freelist_wal_and_recovery(self):
        await self.stop()
        os.environ["NETSOR_QUOTA_MIB"] = "3"
        await self.boot()
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE filler(x BLOB)")
            db.execute("INSERT INTO filler VALUES(zeroblob(3100000))")
        with self.assertRaises(StoragePressure):
            await rpc(1, "inbox_put", update_id=1, payload="normal")
        for uid, actor, text in [(2,1,"/inbox"), (3,2,"/stop"), (4,1,"/erase_mine")]:
            await rpc(1, "inbox_put", update_id=uid, payload=self.private_command(uid, actor, text))
        self.assertFalse((await rpc(1, "check", chat=2, author=2, origin="fake"))["allowed"])
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO filler VALUES(zeroblob(1100000))")
        await rpc(1, "inbox_put", update_id=2, payload="duplicate")
        with self.assertRaises(StoragePressure):
            await rpc(1, "inbox_put", update_id=5, payload=self.private_command(5,1,"/health"))
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM filler")
        await rpc(1, "inbox_put", update_id=1, payload="normal")
        self.assertGreater(self.db.stat().st_size, 3 * 1024**2)
        self.assertEqual(len((await rpc(1, "inbox_read"))["events"]), 4)
