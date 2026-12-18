import asyncio
import base64
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot.ipc import rpc
from bot.records import board_position

BIN = Path(
    os.getenv("NETSOR_SHACHOFEN_BIN", "target/shachofen/release/shachofen")
).resolve()


@unittest.skipUnless(BIN.is_file(), "build Shachofen V2 first")
class Archive(unittest.IsolatedAsyncioTestCase):
    async def test_roundtrip(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(
                os.environ,
                NETSOR_OWNER_ID="1",
                NETSOR_RUNTIME_DIR=d,
                NETSOR_DATABASE_PATH=d + "/db",
                NETSOR_MASTER_KEY_FILE=d + "/key",
                NETSOR_SHACHOFEN_BIN=str(BIN),
            ),
        ):
            Path(d + "/key").write_bytes(os.urandom(32))
            p = subprocess.Popen(["target/debug/netsor-engine"])
            try:
                for _ in range(100):
                    if Path(d + "/engine.sock").exists():
                        break
                    await asyncio.sleep(0.05)
                await rpc(1, "connect", origin="abc")

                await rpc(1, "enable")
                await rpc(1, "discover", origin="abc", chat=2, label="Synthetic")
                src = dict(origin="abc", chat=2, author=2)
                self.assertTrue((await rpc(1, "check", **src))["allowed"])
                await rpc(1, "timer", chat=2, origin="abc", on=True)
                self.assertFalse((await rpc(1, "check", **src))["allowed"])
                await rpc(1, "timer", chat=2, origin="abc", on=False)
                await rpc(1, "source", chat=-90, on=True)
                await rpc(2, "consent", chat=-90, on=True)
                self.assertFalse(
                    (await rpc(1, "check", chat=-90, author=2, origin=""))["allowed"]
                )
                self.assertFalse(
                    (await rpc(1, "check", chat=-90, author=3, origin=""))["allowed"]
                )
                reader, writer = await asyncio.open_unix_connection(d + "/engine.sock")
                frame = dict(
                    user_id=1, op="save", size=1024, mid=90, revision=42, **src
                )
                writer.write(json.dumps(frame).encode() + b"\n")
                self.assertTrue(json.loads(await reader.readline())["ready"])
                writer.write(b"truncated")
                writer.write_eof()
                self.assertEqual(
                    json.loads(await reader.readline())["error"], "storage"
                )
                writer.close()
                await writer.wait_closed()
                self.assertFalse((await rpc(1, "list"))["rows"])
                payload = base64.b64encode(
                    "секрет 🔐".encode() + os.urandom(80)
                ).decode()
                data = dict(**src, mid=3, revision=123, data=payload)
                from bot.ipc import QuotaExceeded

                with sqlite3.connect(d + "/db") as con:
                    con.execute(
                        "INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,pending,created) VALUES('filler',2,1000,2,1,'abc',x'01',zeroblob(52428799),strftime('%s','now'))"
                    )
                with self.assertRaises(QuotaExceeded):
                    await rpc(1, "save", **data)
                await rpc(1, "grant", chat=0, target=2, on=True)
                await rpc(1, "save", **dict(data, mid=99))
                await rpc(1, "grant", chat=0, target=2, on=False)
                await rpc(1, "destination", chat=-123)
                entry = (await rpc(1, "save", **data))["id"]
                with sqlite3.connect(d + "/db") as con:
                    con.execute("DELETE FROM entries WHERE mid IN(99,1000)")
                self.assertEqual((await rpc(1, "save", **data))["added"], 0)
                duplicate = await rpc(1, "save", **data)
                self.assertEqual(duplicate, {"id": entry, "added": 0})
                await rpc(1, "deleted", origin="abc", chat=2, mid=3)
                for _ in range(120):
                    job = await rpc(1, "next")
                    if "data" in job:
                        break
                    await asyncio.sleep(0.2)
                self.assertEqual(job["id"], entry)
                position = board_position(base64.b64decode(job["data"]), entry)
                self.assertGreater(position.ply(), 0)
                self.assertNotIn("секрет".encode(), base64.b64decode(job["data"]))
                self.assertNotIn("data", await rpc(1, "next"))
                with self.assertRaises(PermissionError):
                    await rpc(2, "restore", id=entry)
                await rpc(1, "grant", chat=2, target=2, on=True)
                self.assertEqual((await rpc(2, "restore", id=entry))["data"], payload)
                from bot import recovery

                with patch.dict(os.environ, NETSOR_ENGINE="target/debug/netsor-engine"):
                    root = Path(d) / "backups"
                    snapshot = recovery.backup(Path(d) / "db", root, 1)
                    copy = recovery.backup(Path(d) / "db", root, 1)
                    self.assertFalse(snapshot.exists())
                    self.assertIn(entry, recovery.verify(copy)["records"])
                    export = Path(d) / "recovered"
                    recovery.restore(copy, entry, export)
                    self.assertEqual(export.read_bytes(), base64.b64decode(payload))
                    (copy / "archive.db").unlink()
                    parts = Path(d) / "parts"
                    parts.mkdir()
                    out = Path(d) / "external"
                    with self.assertRaisesRegex(ValueError, "missing part"):
                        recovery.restore(copy, entry, out, parts)
                    part = parts / f"{entry}-1.pgn"
                    part.write_bytes(b"corrupt")
                    with self.assertRaisesRegex(ValueError, "corrupt"):
                        recovery.restore(copy, entry, out, parts)
                    self.assertFalse(out.exists())
                    part.write_bytes(base64.b64decode(job["data"]))
                    recovery.restore(copy, entry, out, parts)
                    self.assertEqual(out.read_bytes(), export.read_bytes())
                    wrong = Path(d) / "wrong"
                    wrong.write_bytes(os.urandom(32))
                    with patch.dict(os.environ, NETSOR_MASTER_KEY_FILE=str(wrong)):
                        with self.assertRaises(subprocess.CalledProcessError):
                            recovery.manifest(copy)
                await rpc(1, "ack", id=entry, n=0, mid=100, chat=-123, attempt=job["attempt"])
                await rpc(1, "graphic", id=entry, chat=-123, mid=101)
                with sqlite3.connect(d + "/db") as con:
                    con.execute("UPDATE parts SET pgn=x'0001'")
                with self.assertRaises(RuntimeError):
                    await rpc(1, "restore", id=entry)
                await rpc(2, "erase", id=entry)
                self.assertFalse((await rpc(1, "list"))["rows"])
                self.assertEqual(
                    sorted((await rpc(1, "cleanup"))["rows"]),
                    [[-123, 100], [-123, 101]],
                )
                item = dict(chat=-123, mid=100)
                self.assertTrue((await rpc(1, "defer_cleanup", **item))["first"])
                self.assertEqual((await rpc(1, "cleanup"))["rows"], [[-123, 101]])
                with sqlite3.connect(d + "/db") as con:
                    con.execute("UPDATE cleanup_retry SET due=0")
                self.assertIn([-123, 100], (await rpc(1, "cleanup"))["rows"])
                self.assertFalse((await rpc(1, "defer_cleanup", **item))["first"])
                await rpc(1, "cleaned", **item)
                with sqlite3.connect(d + "/db") as con:
                    self.assertIsNone(
                        con.execute("SELECT * FROM cleanup_retry").fetchone()
                    )
                from unittest.mock import AsyncMock

                from aiogram.types import Update

                from bot.main import process
                from bot.records import restore

                bot = AsyncMock()
                msg = {
                    "business_connection_id": "abc",
                    "message_id": 19,
                    "date": 1740000000,
                    "text": "Проверка",
                    "from": {"id": 2, "first_name": "Demo", "is_bot": False},
                    "chat": {"id": 2, "first_name": "Demo", "type": "private"},
                }
                await process(
                    bot,
                    1,
                    Update.model_validate({"update_id": 124, "business_message": msg}),
                )
                msg["edit_date"] = 1740000001
                msg["text"] = "Обновлено"
                await process(
                    bot,
                    1,
                    Update.model_validate(
                        {"update_id": 125, "edited_business_message": msg}
                    ),
                )
                edited = (await rpc(1, "list", event="edited"))["rows"]
                self.assertEqual(len(edited), 2)
                self.assertFalse((await rpc(1, "list", event="deleted"))["rows"])
                self.assertFalse(
                    (await rpc(1, "check", chat=2, origin="abc", author=1))["allowed"]
                )
                await rpc(1, "deleted", origin="abc", chat=2, mid=19)
                for _ in range(120):
                    items = (await rpc(1, "list"))["rows"]
                    if all(row[4] for row in items):
                        break
                    await asyncio.sleep(0.2)
                await restore(bot, 1, items[0][0])
                bot.send_message.assert_awaited_once_with(
                    1, "Обновлено", protect_content=True, disable_web_page_preview=True
                )
                from bot.menu import menu

                await rpc(1, "deleted", origin="abc", chat=2, mid=19)
                self.assertEqual(
                    len((await rpc(1, "list", event="deleted"))["rows"]), 1
                )
                self.assertEqual(
                    len((await rpc(1, "history", id=items[0][0]))["rows"]), 2
                )
                for action in [
                    "home",
                    "sources:0",
                    "security",
                    "audit:0",
                    "rights:0",
                    "candidates:0",
                    "item:" + items[0][0],
                    "list:0:",
                    "history:0:" + items[0][0],
                    "calendar:today",
                ]:
                    await menu(bot, 1, 1, action)
                await rpc(1, "grant", chat=2, target=2, on=False)
                await menu(bot, 1, 2, "item:" + items[0][0])
                self.assertNotIn(
                    "ask:restore:", str(bot.send_message.await_args.kwargs)
                )
                # A brand-new private chat is archived on its very first event.
                msg["chat"]["id"] = 77
                msg["from"]["id"] = 77
                bot.reset_mock()
                await process(
                    bot,
                    1,
                    Update.model_validate({"update_id": 126, "business_message": msg}),
                )
                self.assertEqual(len((await rpc(1, "list", chat=77))["rows"]), 0)
                bot.send_message.assert_not_awaited()
                await rpc(77, "consent", chat=77, on=False)
                await process(
                    bot,
                    1,
                    Update.model_validate({"update_id": 127, "business_message": msg}),
                )
                self.assertEqual(len((await rpc(1, "list", chat=77))["rows"]), 0)
                with self.assertRaises(PermissionError):
                    await rpc(1, "source", chat=77, on=True)
                from bot.ipc import settings
                from bot.records import export_dialog

                await settings(1, ("dialog", 1))
                msg["chat"]["id"] = 2
                for author in [1, 2]:
                    msg["from"]["id"] = author
                    msg["message_id"] = 100 + author
                    await process(
                        bot,
                        1,
                        Update.model_validate(
                            {"update_id": 130 + author, "business_message": msg}
                        ),
                    )
                with self.assertRaises(PermissionError):
                    await rpc(2, "dialog", chat=2)
                await menu(bot, 1, 1, "dialogs:0")
                first = bot.send_message.await_args.kwargs[
                    "reply_markup"
                ].inline_keyboard[0][0]
                self.assertEqual(first.callback_data, "download:2:0")
                await menu(bot, 1, 1, first.callback_data)
                self.assertIn("Markdown", bot.send_message.await_args.args[1])
                self.assertTrue(
                    bot.send_message.await_args.kwargs["reply_markup"]
                    .inline_keyboard[0][0]
                    .callback_data.startswith("confirm:")
                )
                with self.assertRaises(PermissionError):
                    await menu(bot, 1, 2, "dialogs:0")
                await export_dialog(bot, 1, 2)
                self.assertEqual(
                    bot.send_document.await_args.args[1]
                    .data.decode()
                    .count("Обновлено"),
                    2,
                )
                await rpc(1, "pin_set", code="620457")
                await rpc(1, "lock")
                with self.assertRaises(PermissionError):
                    await rpc(1, "metrics")
                with self.assertRaises(PermissionError):
                    await rpc(1, "list")
                with self.assertRaises(PermissionError):
                    await rpc(1, "restore", id=items[0][0])
                with self.assertRaises(PermissionError):
                    await rpc(1, "grant", target=2, chat=2, on=True)
                with self.assertRaises(PermissionError):
                    await rpc(2, "enable")
                with self.assertRaises(PermissionError):
                    await rpc(2, "audit")
                self.assertTrue((await rpc(1, "check", **src))["allowed"])
                self.assertTrue((await rpc(1, "pin_verify", code="620457"))["ok"])
                with sqlite3.connect(d + "/db") as con:
                    con.execute("UPDATE pins SET unlocked_until=0")
                    self.assertNotIn(
                        b"620457",
                        con.execute("SELECT verifier FROM pins").fetchone()[0],
                    )
                    self.assertNotIn(
                        b"Demo",
                        con.execute(
                            "SELECT label FROM sources WHERE chat=2"
                        ).fetchone()[0],
                    )
                self.assertTrue((await rpc(1, "pin_state"))["locked"])
                for _ in range(5):
                    bad = await rpc(1, "pin_verify", code="012345")
                self.assertGreater(bad["wait"], 0)
                self.assertFalse((await rpc(1, "pin_verify", code="620457"))["ok"])
                with sqlite3.connect(d + "/db") as con:
                    con.execute("UPDATE pins SET blocked_until=0")
                    con.executemany(
                        "INSERT INTO audit_events(actor,action,created) VALUES(1,'restore',strftime('%s','now'))",
                        [()] * 5,
                    )
                await rpc(1, "pin_remove", code="620457")
                with self.assertRaises(BlockingIOError):
                    await rpc(1, "restore", id=items[0][0])
                await rpc(1, "connect", origin=None)
                self.assertFalse((await rpc(1, "check", **src))["allowed"])
            finally:
                p.terminate()
                p.wait()

    async def test_unavailable_codec_and_restart(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(
                os.environ,
                NETSOR_OWNER_ID="1",
                NETSOR_RUNTIME_DIR=d,
                NETSOR_DATABASE_PATH=d + "/db",
                NETSOR_MASTER_KEY_FILE=d + "/key",
                NETSOR_SHACHOFEN_BIN=d + "/codec",
            ),
        ):
            key = Path(d) / "key"
            codec = Path(d) / "codec"
            (Path(d) / "netsor-v2").symlink_to(BIN.with_name("netsor-v2"))
            os.environ["NETSOR_COMPACT"] = "0"
            key.write_bytes(os.urandom(32))
            codec.symlink_to(BIN)

            async def boot():
                proc = await asyncio.create_subprocess_exec(
                    "target/debug/netsor-engine"
                )
                self.addAsyncCleanup(stop, proc)
                for _ in range(120):
                    self.assertIsNone(proc.returncode)
                    try:
                        await rpc(1, "status")
                        return proc
                    except (FileNotFoundError, ConnectionRefusedError):
                        await asyncio.sleep(0.05)
                self.fail("startup timeout")

            async def stop(proc):
                if proc.returncode is None:
                    proc.terminate()
                    await proc.wait()

            first = await boot()
            item = dict(update_id=77, payload='{"text":"inbox canary"}')
            await rpc(1, "inbox_put", **item)
            await rpc(1, "inbox_put", **item)
            with self.assertRaises(PermissionError):
                await rpc(2, "inbox_read")
            self.assertEqual(len((await rpc(1, "inbox_read"))["events"]), 1)
            with sqlite3.connect(d + "/db") as con:
                raw = con.execute("SELECT payload FROM inbox").fetchone()[0]
                self.assertNotIn(b"inbox canary", raw)
            codec.unlink()
            await rpc(1, "connect", origin="test")
            await rpc(1, "destination", chat=-1)
            await rpc(1, "enable")
            await rpc(1, "discover", origin="test", chat=2, label="Synthetic")
            secret = b"synthetic test canary 58da439fc"
            result = await rpc(
                1,
                "save",
                chat=2,
                author=2,
                mid=1,
                revision=1,
                origin="test",
                data=base64.b64encode(secret).decode(),
            )
            await rpc(1, "deleted", origin="test", chat=2, mid=1)
            with sqlite3.connect(d + "/db") as con:
                for _ in range(80):
                    if con.execute("SELECT failures FROM entries").fetchone()[0]:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(
                    con.execute("SELECT failures FROM entries").fetchone()[0], 1
                )
                self.assertNotIn("data", await rpc(1, "next"))
                for file in Path(d).glob("db*"):
                    self.assertNotIn(secret, file.read_bytes())
                await stop(first)
                con.execute("UPDATE entries SET retry=strftime('%s','now')+600")
                con.execute(
                    "INSERT INTO parts(entry,n,pgn) SELECT id,0,x'01' FROM entries"
                )
                con.commit()
                codec.symlink_to(BIN)
                paused = await boot()
                [(seq, payload)] = (await rpc(1, "inbox_read"))["events"]
                self.assertEqual(payload, item["payload"])
                self.assertTrue((await rpc(1, "inbox_claim", seq=seq))["claimed"])
                self.assertFalse((await rpc(1, "inbox_claim", seq=seq))["claimed"])
                await rpc(1, "inbox_done", seq=seq)
                self.assertFalse((await rpc(1, "inbox_read"))["events"])
                self.assertNotIn("data", await rpc(1, "next"))
                await stop(paused)
                codec.unlink()
                con.execute("UPDATE entries SET retry=0")
            codec.symlink_to(BIN)
            await boot()
            for _ in range(100):
                job = await rpc(1, "next")
                if "id" in job:
                    break
                await asyncio.sleep(0.1)
            self.assertEqual(job["id"], result["id"])
