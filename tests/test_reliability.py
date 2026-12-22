import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetFile
from aiogram.types import Message, Update

from bot import inbox, main, receipts, records
from bot.ipc import StoragePressure


def private(uid, text, actor=1):
    return Update.model_validate(
        {
            "update_id": uid,
            "message": {
                "message_id": uid,
                "date": 1740000000,
                "text": text,
                "chat": {"type": "private", "id": actor},
                "from": {"id": actor, "first_name": "A", "is_bot": False},
            },
        }
    )


class Reliability(unittest.IsolatedAsyncioTestCase):
    async def test_caption_and_missing_marker(self):
        for reason in ("disabled", "oversize", "unavailable", "ok"):
            uploads = []

            async def rpc(uid, op, **args):
                if op == "save":
                    uploads.append(args["upload"].read())
                    self.assertEqual(args["media"], reason == "ok")
                    self.assertEqual(args["missing_media"], reason != "ok")
                    self.assertEqual(args["index"], "caption")
                return {"allowed": True}

            async def download(file, destination, **kwargs):
                destination.write(b"abc")
                if reason == "unavailable":
                    raise TelegramBadRequest(
                        method=GetFile(file_id="file"), message="gone"
                    )

            msg = Message.model_validate(
                {
                    "message_id": 1,
                    "date": 1740000000,
                    "business_connection_id": "fake",
                    "chat": {"id": 2, "type": "private"},
                    "from": {"id": 2, "is_bot": False, "first_name": "Demo"},
                    "caption": "caption",
                    "document": {
                        "file_id": "file",
                        "file_unique_id": "unique",
                        "file_size": 45000001 if reason == "oversize" else 3,
                    },
                }
            )
            bot = AsyncMock()
            bot.download.side_effect = download
            cfg = dict(
                dialog=True,
                media=reason != "disabled",
                markdown_threshold=100,
                search=True,
                deletions=False,
            )
            with (
                patch("bot.records.settings", return_value=cfg),
                patch("bot.records.rpc", rpc),
            ):
                await records.capture(bot, 1, msg, False, 1)
                await records.capture(
                    bot,
                    1,
                    msg.model_copy(update={"has_protected_content": True}),
                    False,
                    2,
                )
            self.assertEqual(len(uploads), 1)
            with zipfile.ZipFile(io.BytesIO(uploads[0])) as archive:
                item = json.loads(archive.read("metadata.json"))
                self.assertEqual(item["text"], "caption")
                if reason == "ok":
                    self.assertEqual(archive.read("media"), b"abc")
                    self.assertNotIn("missing_media", item)
                else:
                    self.assertNotIn("media", archive.namelist())
                    for fmt in ("json", "md", "html"):
                        self.assertIn(reason.encode(), records.transcript([item], fmt))

    async def test_invalid_update_keeps_prefix(self):
        good = private(1, "/help").model_dump_json(exclude_unset=True, by_alias=True)
        for bad in ("not json", '{"update_id":2,"message":{}}'):
            rows = [[1, good], [2, bad], [3, good]]
            with patch("bot.inbox.rpc", side_effect=[{"events": rows}, {}]) as rpc:
                self.assertEqual([w.update_id for w in await inbox.read_work(1)], [1])
                rpc.assert_awaited_with(1, "inbox_invalid", seq=2)

    async def test_pressure_keeps_offset_but_admits_withdrawal(self):
        bot = AsyncMock()
        batch = [
            private(1, "/start"),
            private(2, "/stop", 2),
            private(3, "/erase_mine"),
        ]
        bot.get_updates.side_effect = [batch, asyncio.CancelledError]
        with (
            patch("bot.inbox.rpc", side_effect=[StoragePressure(), {}]) as rpc,
            patch("bot.inbox.asyncio.sleep", new_callable=AsyncMock),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await inbox.receive(bot, 1, [], asyncio.Event())
            self.assertIsNone(bot.get_updates.await_args.kwargs["offset"])
            self.assertEqual(
                [c.kwargs["update_id"] for c in rpc.await_args_list], [1, 2]
            )

    async def test_receipt_only_retry_and_restart(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "receipt"
        for op in ("ack", "graphic"):
            fields = dict(id="entry", mid=55, chat=-5)
            if op == "ack":
                fields.update(n=1, attempt=7)
            rpc = AsyncMock(side_effect=[ConnectionError(), {"accepted": True}])
            with patch("bot.receipts.asyncio.sleep", new_callable=AsyncMock):
                await receipts.confirm(rpc, 1, path, op, **fields)
            self.assertEqual(rpc.await_count, 2)
            self.assertEqual(rpc.await_args_list[0], rpc.await_args_list[1])
            with self.assertRaises(asyncio.CancelledError):
                await receipts.confirm(
                    AsyncMock(side_effect=asyncio.CancelledError), 1, path, op, **fields
                )
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            replay = AsyncMock(return_value={"accepted": False})
            await receipts.recover(replay, 1, path)
            replay.assert_awaited_once_with(1, op, **fields)
            self.assertFalse(path.exists())

    async def test_deliver_never_resends_on_receipt_outage(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "receipt"
        bot = AsyncMock()
        bot.send_document.return_value.message_id = 55
        bot.send_photo.return_value.message_id = 56
        calls = []

        async def rpc(uid, op, **args):
            if op == "cleanup":
                return {"rows": []}
            if op == "next":
                return dict(
                    id="entry",
                    chat=-7,
                    data="eA==",
                    created=1,
                    attempt=2,
                    n=0,
                    graphics=True,
                )
            calls.append((op, args))
            if len(calls) in (1, 3):
                raise ConnectionError
            return {"accepted": True}

        async def sleep(seconds):
            if seconds != 2:
                raise asyncio.CancelledError

        with (
            patch("bot.main.rpc", rpc),
            patch("bot.main.select", new_callable=AsyncMock),
            patch("bot.main.board", return_value=b"png"),
            patch("bot.main.asyncio.sleep", sleep),
            patch("bot.receipts.journal", return_value=path),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await main.deliver(bot, 1, "test")
        bot.send_document.assert_awaited_once()
        bot.send_photo.assert_awaited_once()
        self.assertEqual([x[0] for x in calls], ["ack", "ack", "graphic", "graphic"])
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(calls[2], calls[3])

    async def test_stalled_media_cannot_block_diagnostics(self):
        media = Update(update_id=1, business_message=private(1, "text").message)
        stalled = asyncio.Event()
        done = asyncio.Event()
        started = []
        claimed = set()

        def dump(event):
            return event.model_dump_json(
                exclude_unset=True, exclude_none=True, by_alias=True
            )

        async def rpc(uid, op, **args):
            if op == "inbox_read":
                if args["priority"]:
                    await stalled.wait()
                    return {
                        "events": [
                            (n, dump(private(n, cmd, 9)))
                            for n, cmd in [
                                (20, "/inbox"),
                                (21, "/health"),
                                (22, "/server"),
                            ]
                            if n not in claimed
                        ]
                    }
                return {"events": [(1, dump(media))]}
            if op == "inbox_claim":
                claimed.add(args["seq"])
                return {"claimed": True}
            return {}

        async def handle(bot, owner, update):
            started.append(update.update_id)
            if update.update_id == 1:
                stalled.set()
                await asyncio.Future()
            if update.update_id == 22:
                done.set()

        async def receive(*args):
            await asyncio.Future()

        with patch("bot.inbox.receive", receive), patch("bot.inbox.rpc", rpc):
            task = asyncio.create_task(
                inbox.run(None, 9, [], handle, lambda u: bool(u.business_message))
            )
            try:
                await asyncio.wait_for(done.wait(), 3)
                self.assertEqual(started, [1, 20, 21, 22])
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
