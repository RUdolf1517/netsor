import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot import maintenance
from bot.i18n import language, select
from bot.menu import command, menu


class Management(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "inbox").mkdir()
        (self.root / "current").write_text("v1")
        (self.root / "staged").write_text("v2")
        self.enterContext(patch.object(maintenance, "CONTROL", self.root))
        self.enterContext(patch.object(maintenance, "_pending", None))
        self.show = AsyncMock()

    async def confirm(self, action):
        await maintenance.panel(1, 1, "prepare", [action], self.show)
        return self.show.await_args.args[1][0][0][1].split(":")[1]

    async def test_only_owner_and_single_use(self):
        self.assertEqual(command("/server"), "server")
        for action, name in [("update", "update-v2"), ("restart", "restart")]:
            nonce = await self.confirm(action)
            with self.assertRaises(PermissionError):
                await maintenance.panel(2, 1, "apply", [nonce], self.show)
            self.assertFalse((self.root / "inbox" / name).exists())
            await maintenance.panel(1, 1, "apply", [nonce], self.show)
            self.assertTrue((self.root / "inbox" / name).is_dir())
            with self.assertRaises(PermissionError):
                await maintenance.panel(1, 1, "apply", [nonce], self.show)

    async def test_changed_release_or_expiry(self):
        nonce = await self.confirm("update")
        (self.root / "staged").write_text("v3")
        await maintenance.panel(1, 1, "apply", [nonce], self.show)
        nonce = await self.confirm("restart")
        with patch.object(maintenance, "time") as clock:
            clock.monotonic.return_value = 1e12
            await maintenance.panel(1, 1, "apply", [nonce], self.show)
        self.assertFalse(list((self.root / "inbox").iterdir()))

    async def test_languages(self):
        self.assertEqual(command("/language"), "lang")
        bot = AsyncMock()
        status = dict(
            enabled=True,
            connected=True,
            destination=-1,
            count=0,
            pending=0,
            failed=0,
            uncertain=0,
        )
        with (
            patch("bot.menu.rpc", new_callable=AsyncMock, return_value=status),
            patch(
                "bot.menu.settings", return_value={"dialog": True, "deletions": True}
            ),
            patch("bot.i18n.rpc", new_callable=AsyncMock) as rpc,
        ):
            for code, label in [("en", "Full dialogs"), ("ru", "Полные диалоги")]:
                rpc.return_value = {"lang": code}
                await menu(bot, 1, 1, "lang:" + code)
                rpc.assert_awaited_with(1, "language", lang=code)
                markup = bot.send_message.await_args.kwargs["reply_markup"]
                self.assertIn(label, markup.inline_keyboard[0][0].text)
                self.assertEqual(
                    markup.inline_keyboard[0][0].callback_data, "dialogs:0"
                )
            rpc.return_value = {"lang": "ru"}
            await select(1, "en")
            self.assertEqual(language.get(), "ru")

    async def test_confirmation_is_private_and_single_use(self):
        from bot.guard import confirmation, consume

        payload = confirmation(1, "erase:record")
        token = payload.split(":")[1]
        with self.assertRaises(PermissionError):
            consume(2, token)
        self.assertEqual(consume(1, token), "erase:record")
        with self.assertRaises(PermissionError):
            consume(1, token)
        with patch(
            "bot.menu.rpc", new_callable=AsyncMock, return_value={"locked": False}
        ) as rpc:
            with self.assertRaises(PermissionError):
                await menu(AsyncMock(), 1, 1, "erase:record")
            self.assertFalse(any(c.args[1] == "erase" for c in rpc.await_args_list))

    async def test_keypad_and_calendar(self):
        from bot.guard import keypad
        from bot.panels import calendar

        self.assertIn(("29", "list:0:date=2028-02-29"), calendar("2028-02")[6])
        with patch(
            "bot.guard.rpc", new_callable=AsyncMock, return_value={"ok": True}
        ) as rpc:
            await keypad(1, "pin", ["set"], self.show)
            for digit in "908271" * 2:
                prompt, grid, _ = self.show.await_args.args
                self.assertNotIn("908271", prompt)
                data = next(key for row in grid for label, key in row if label == digit)
                await keypad(1, "key", [data.split(":")[1]], self.show)
            rpc.assert_awaited_once_with(1, "pin_set", code="908271")
