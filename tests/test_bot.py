import base64
import io
import json
import unittest
import zipfile
from unittest.mock import AsyncMock, patch

from aiogram.types import Message, Update

from bot.main import process
from bot.menu import HOME, command, keyboard
from bot.records import board, bundle, eligible


def message(**fields):
    return Message.model_validate(
        dict(
            message_id=15,
            date=1740000000,
            chat=dict(type="private", id=2, first_name="Чат"),
            business_connection_id="conn",
            **{"from": dict(id=2, is_bot=False, first_name="Имя")},
            **fields,
        )
    )


class Telegram(unittest.IsolatedAsyncioTestCase):
    def test_formats(self):
        m = message(
            caption="Пример 🐍",
            caption_entities=[dict(type="bold", offset=0, length=6)],
            document=dict(
                file_id="file", file_unique_id="stable", file_name="test.bin"
            ),
        )
        with zipfile.ZipFile(
            io.BytesIO(base64.b64decode(bundle(m, 3, b"\x00\xff")))
        ) as z:
            self.assertIn("*Пример*", z.read("message.md").decode())
            self.assertEqual(z.read("media"), b"\x00\xff")
            self.assertEqual(
                json.loads(z.read("metadata.json"))["filename"], "test.bin"
            )
        self.assertTrue(board(b'[Event "Test"]\n\n1. e4 e5 *\n').startswith(b"\x89PNG"))
        self.assertEqual(len(keyboard(HOME).inline_keyboard), 3)
        self.assertEqual(command("/days 10"), "ask:set:retention_days:10")

    def test_privacy(self):
        for flag in [
            "has_protected_content",
            "ttl_seconds",
            "is_view_once",
            "view_once",
        ]:
            self.assertFalse(eligible(message(text="ignore", **{flag: True})))
        self.assertTrue(eligible(message(text="hello")))

    async def test_updates(self):
        with patch("bot.main.rpc", new_callable=AsyncMock) as call:
            await process(
                None,
                1,
                Update.model_validate(
                    dict(
                        update_id=9,
                        deleted_business_messages=dict(
                            business_connection_id="abc",
                            chat=dict(type="private", id=2),
                            message_ids=[1, 2],
                        ),
                    )
                ),
            )
            self.assertEqual(call.await_count, 2)
            call.assert_awaited_with(1, "deleted", origin="abc", chat=2, mid=2)
        with (
            patch(
                "bot.main.rpc", new_callable=AsyncMock, return_value={"connected": True}
            ),
            patch("bot.main.capture", new_callable=AsyncMock) as capture,
        ):
            m = message(text="test")
            await process(None, 1, Update(update_id=10, edited_business_message=m))
            capture.assert_awaited_once_with(None, 1, m, True, 10)

    async def test_cleanup_retries_forbidden(self):
        from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
        from aiogram.methods import DeleteMessage

        from bot.main import cleanup

        bot = AsyncMock()
        method = DeleteMessage(chat_id=-1, message_id=2)
        bot.delete_message.side_effect = [
            TelegramForbiddenError(method=method, message="Forbidden"),
            TelegramBadRequest(method=method, message="Message to delete not found"),
            True,
        ]
        with patch("bot.main.rpc", new_callable=AsyncMock) as call:
            call.side_effect = [
                {"rows": [(-1, 2), (-1, 3), (-1, 4)]},
                {"first": True},
                {},
                {},
            ]
            await cleanup(bot, 1)
            self.assertEqual(
                [(c.args[1], c.kwargs.get("mid")) for c in call.await_args_list],
                [
                    ("cleanup", None),
                    ("defer_cleanup", 2),
                    ("cleaned", 3),
                    ("cleaned", 4),
                ],
            )
            bot.send_message.assert_awaited_once()

    def test_limit_during_download(self):
        from bot.records import LimitedWriter

        out = io.BytesIO()
        sink = LimitedWriter(out)
        sink.size = 44_999_999
        sink.write(b"x")
        with self.assertRaises(ValueError):
            sink.write(b"y")
        self.assertEqual(out.getvalue(), b"x")

    async def test_durable_receipt(self):
        import asyncio

        from bot.inbox import Work, receive

        update = Update(update_id=9, business_message=message(text="test"))
        bot = AsyncMock()
        bot.get_updates.side_effect = [[update], asyncio.CancelledError()]
        wake = asyncio.Event()
        with patch("bot.inbox.rpc", new_callable=AsyncMock) as call:
            with self.assertRaises(asyncio.CancelledError):
                await receive(bot, 1, [], wake)
            self.assertTrue(wake.is_set())
            self.assertEqual(call.await_args.args, (1, "inbox_put"))
            self.assertEqual(bot.get_updates.await_args.kwargs["offset"], 10)
            replay = Work(50, call.await_args.kwargs["payload"])
            self.assertEqual(replay.update_id, 50)
            self.assertEqual(replay.original.update_id, 9)
            self.assertEqual(replay.business_message.from_user.id, 2)

    async def test_partial_link_preview_does_not_block_next_event(self):
        import asyncio

        from bot.inbox import Work, receive

        first = message(text="synthetic", link_preview_options={"is_disabled": False})
        batch = [
            Update(update_id=9, business_message=first),
            Update(update_id=10, edited_business_message=message(text="revision")),
        ]
        bot = AsyncMock()
        bot.get_updates.side_effect = [batch, asyncio.CancelledError()]
        with patch("bot.inbox.rpc", new_callable=AsyncMock) as call:
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(receive(bot, 1, [], asyncio.Event()), 2)
            self.assertEqual(call.await_count, 2)
            self.assertEqual(bot.get_updates.await_args.kwargs["offset"], 11)
            payload = call.await_args_list[0].kwargs["payload"]
            preview = json.loads(payload)["business_message"]["link_preview_options"]
            self.assertEqual(preview, {"is_disabled": False})
            self.assertFalse(Work(1, payload).business_message.link_preview_options.is_disabled)
            self.assertEqual(Work(2, call.await_args.kwargs["payload"]).original.update_id, 10)

    async def test_receipt_outage_retains_offset(self):
        import asyncio

        from bot.inbox import receive

        update = Update(update_id=20, business_message=message(text="test"))
        bot = AsyncMock()
        bot.get_updates.side_effect = [
            OSError("network"),
            [update],
            [update],
            asyncio.CancelledError(),
        ]
        with (
            patch("bot.inbox.rpc", new_callable=AsyncMock) as call,
            patch("bot.inbox.asyncio.sleep", new_callable=AsyncMock),
        ):
            call.side_effect = [OSError("storage"), {"ok": True}]
            with self.assertRaises(asyncio.CancelledError):
                await receive(bot, 1, [], asyncio.Event())
            offsets = [c.kwargs["offset"] for c in bot.get_updates.await_args_list]
            self.assertEqual(offsets, [None, None, None, 21])

    async def test_network_outage_does_not_consume_failure_budget(self):
        from aiogram.exceptions import TelegramNetworkError, TelegramServerError
        from aiogram.methods import GetFile

        from bot.inbox import Work, dispatch_work

        event = Update(update_id=22, business_message=message(text="test"))
        work = Work(42, event.model_dump_json())
        method = GetFile(file_id="synthetic")
        handle = AsyncMock()
        with patch("bot.inbox.rpc", new_callable=AsyncMock) as call:
            for failure in (
                TelegramNetworkError(method=method, message="offline"),
                TelegramServerError(method=method, message="offline"),
                TimeoutError(),
                ConnectionResetError(),
            ):
                handle.side_effect = failure
                with self.assertRaises(type(failure)):
                    await dispatch_work(None, 1, handle, work)
            call.assert_not_awaited()
            handle.side_effect = None
            await dispatch_work(None, 1, handle, work)
            call.assert_awaited_once_with(1, "inbox_done", seq=42)

    async def test_skip_outgoing_before_inbox(self):
        import asyncio

        from bot.inbox import receive

        m = message(text="outgoing")
        m = m.model_copy(update={"from_user": m.from_user.model_copy(update={"id": 1})})
        bot = AsyncMock()
        bot.get_updates.side_effect = [
            [Update(update_id=22, business_message=m)],
            asyncio.CancelledError(),
        ]
        with (
            patch("bot.inbox.settings", return_value={"dialog": False}),
            patch("bot.inbox.rpc") as put,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await receive(bot, 1, [], asyncio.Event())
            put.assert_not_awaited()
            self.assertEqual(bot.get_updates.await_args.kwargs["offset"], 23)

    async def test_dialog_zip(self):
        from bot.records import export_dialog

        m = message(
            caption="demo",
            document=dict(
                file_id="file", file_unique_id="stable", file_name="../../test.bin"
            ),
        )
        raw = base64.b64decode(bundle(m, 3, b"synthetic"))

        async def rpc(uid, op, **kw):
            if op == "dialog" and not kw["after"]:
                kw["download"].write(raw)
                return {"size": len(raw), "after": 1}
            return {}

        bot = AsyncMock()
        with patch("bot.records.rpc", rpc):
            await export_dialog(bot, 1, 2)
        with zipfile.ZipFile(
            io.BytesIO(bot.send_document.await_args.args[1].data)
        ) as z:
            self.assertEqual(z.read("media/1.bin"), b"synthetic")
            self.assertIn(b"demo", z.read("dialog.md"))

    def test_structured_transcripts(self):
        from bot.records import transcript

        rows = [
            dict(
                message=i,
                author=2,
                date="2026-01-01",
                edited=None,
                group="1",
                name="A",
                text=text,
            )
            for i, text in [(2, "<script>"), (1, "Привет"), (1, "Утро")]
        ]
        data = json.loads(transcript(rows, "json", "album"))
        self.assertEqual([x["message"] for x in data], [1, 1, 2])
        self.assertIn("+Утро", data[1]["diff"])
        self.assertNotIn(b"<script>", transcript(rows, "html"))
        self.assertIn(b"&lt;script&gt;", transcript(rows, "html"))
        self.assertIn(b"~~~diff", transcript(rows, "md"))
        self.assertEqual(command("/grant 2 3 24"), "ask:grant:2:3:1:24")
        self.assertEqual(command("/erase_mine"), "ask:erase_mine")
        self.assertEqual(
            command("/export 3 json 2026-01-01 2026-01-02"),
            "download:3:0:json:1767225600:1767398400",
        )

class ReceiptOrder(unittest.TestCase):
    def test_interleaved_edits(self):
        from bot.records import transcript

        for fmt in ("html", "md", "json"):
            rows = [
                dict(message=mid, author=2, date="2026-01-01", edited=edit,
                     group=None, name="A", text=body)
                for mid, body, edit in [(2, "first", None), (1, "second", None),
                                         (2, "third", "2026-01-02")]
            ]
            body = transcript(rows, fmt).decode()
            self.assertLess(body.index("first"), body.index("second"))
            self.assertLess(body.index("second"), body.index("third"))
            self.assertIn("+third", body)
