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
        self.assertEqual(len(keyboard(HOME).inline_keyboard), 5)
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

    async def test_poll_skips_broken_event(self):
        import asyncio

        from bot.main import poll

        bot = AsyncMock()
        m = message(text="test")
        batch = [Update(update_id=i, business_message=m) for i in [3, 4]]
        bot.get_updates.side_effect = [batch, batch, batch, asyncio.CancelledError()]
        with (
            patch(
                "bot.main.process", side_effect=[AttributeError()] * 3 + [None]
            ) as handler,
            patch("bot.main.select"),
            patch("bot.main.asyncio.sleep"),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await poll(bot, 1)
        self.assertEqual(handler.await_count, 4)
        self.assertEqual(bot.get_updates.await_args.kwargs["offset"], 5)
