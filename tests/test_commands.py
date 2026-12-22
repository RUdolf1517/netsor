import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from bot.commands import register
from bot.i18n import language
from bot.menu import command, menu, private_action


class PrivateCommands(unittest.IsolatedAsyncioTestCase):
    async def test_shortcuts_use_callers_permissions(self):
        for cmd, query in [
            ("/archive", {"event": ""}),
            ("/media", {"media": True}),
            ("/edited", {"event": "edited"}),
            ("/deleted", {"event": "deleted"}),
            ("/history " + "AB" * 12, {"id": "ab" * 12}),
        ]:
            with (
                patch("bot.menu.rpc", new_callable=AsyncMock, return_value={}),
                patch(
                    "bot.panels.rpc", new_callable=AsyncMock, return_value={"rows": []}
                ) as rpc,
            ):
                await menu(AsyncMock(), 1, 23, command(cmd))
                op = "history" if "id" in query else "list"
                rpc.assert_awaited_once_with(23, op, offset=0, **query)
        self.assertEqual(command("/calendar"), "calendar:today")
        for text in ("/history", "/history abc", "/history " + ":" * 24):
            self.assertEqual(command(text), "history_help")

    async def test_help_and_privacy(self):
        with patch("bot.menu.rpc", new_callable=AsyncMock, return_value={}) as rpc:
            for lang, label in [
                ("ru", "Доступные записи"),
                ("en", "Accessible records"),
            ]:
                language.set(lang)
                for text, expected in [
                    ("/help", label),
                    ("/id", "2345"),
                    ("/privacy", "/stop"),
                ]:
                    bot = AsyncMock()
                    await menu(bot, 1, 2345, command(text))
                    reply = bot.send_message.await_args
                    self.assertIn(expected, reply.args[1])
                    self.assertNotIn("/server", reply.args[1])
                    self.assertTrue(reply.kwargs["protect_content"])
            self.assertTrue(
                all(c.args[1] in ("status", "pin_state") for c in rpc.await_args_list)
            )

    async def test_locked(self):
        with (
            patch(
                "bot.menu.rpc", new_callable=AsyncMock, return_value={"locked": True}
            ),
            patch("bot.panels.rpc", new_callable=AsyncMock) as rpc,
        ):
            await menu(AsyncMock(), 1, 23, command("/archive"))
            rpc.assert_not_awaited()

    async def test_telegram_registration(self):
        bot = AsyncMock()
        custom = BotCommand(command="custom", description="Custom")
        bot.get_my_commands.return_value = [custom]
        await register(bot)
        calls = bot.set_my_commands.await_args_list
        self.assertEqual([c.kwargs["language_code"] for c in calls], [None, "ru", "en"])
        for call in calls:
            self.assertIsInstance(call.kwargs["scope"], BotCommandScopeAllPrivateChats)
            names = [c.command for c in call.args[0]]
            self.assertEqual(names, ["start", "archive", "help", "privacy"])
        bot.get_my_commands.side_effect = [c.args[0] for c in calls]
        bot.set_my_commands.reset_mock()
        await register(bot)
        bot.set_my_commands.assert_not_awaited()

    def test_public_dispatch(self):
        for text, action in [
            ("/start", "home"),
            ("/archive", "list:0:"),
            ("/privacy", "privacy"),
            ("/help", "help"),
            ("/stop", "stop"),
            ("/stop@bot", "stop"),
            ("/server", "home"),
            ("/erase_mine", "home"),
            ("/search foo", "home"),
            ("/language", "home"),
            ("/security", "home"),
        ]:
            self.assertEqual(private_action(2, 1, text), action)
        self.assertEqual(private_action(1, 1, "/server"), "server")

    async def test_privacy_when_locked(self):
        bot = AsyncMock()
        with patch("bot.menu.rpc", return_value={"locked": True}) as rpc:
            await menu(bot, 1, 2, "privacy", 42)
            rows = bot.edit_message_text.await_args.kwargs[
                "reply_markup"
            ].inline_keyboard
            self.assertTrue(rows[0][0].url.endswith("/main/PRIVACY.md"))
            self.assertEqual(rows[1][0].callback_data, "stop")
            await menu(bot, 1, 2, rows[2][0].callback_data)
            self.assertIn("pin:unlock", str(bot.send_message.await_args))
            await menu(bot, 1, 2, "stop")
            rpc.assert_awaited_with(2, "consent", chat=2, on=False)
            self.assertNotIn(
                "erase_mine", [call.args[1] for call in rpc.await_args_list]
            )

    async def test_prompt_isolation_and_navigation(self):
        bot = AsyncMock()
        with patch("bot.menu.rpc", return_value={}):
            await menu(bot, 1, 2, "searchhelp")
            self.assertEqual(private_action(3, 1, "other"), "home")
            self.assertEqual(private_action(2, 1, "a:b"), "search:a:b")
            self.assertEqual(private_action(2, 1, "again"), "home")
            await menu(bot, 1, 2, "label:abc")
            self.assertEqual(private_action(2, 1, "-"), "tag:abc:")
            await menu(bot, 1, 2, "lookup")
            self.assertEqual(private_action(2, 1, "123"), "list:0:chat=123")
            await menu(bot, 1, 2, "searchhelp")
            await menu(bot, 1, 2, "home")
            self.assertEqual(private_action(2, 1, "cancelled"), "home")
            for section in ("access", "archive", "search"):
                await menu(bot, 1, 2, "guide:" + section, 5)
                self.assertIn("help", str(bot.edit_message_text.await_args))

    async def test_withdraw_then_erase(self):
        for lang in ("ru", "en"):
            language.set(lang)
            bot = AsyncMock()
            with patch("bot.menu.rpc", return_value={"removed": 1}) as rpc:
                await menu(bot, 1, 2, "stop", 10)
                rows = bot.edit_message_text.await_args.kwargs[
                    "reply_markup"
                ].inline_keyboard
                self.assertEqual(rows[0][0].callback_data, "ask:erase_mine")
                await menu(bot, 1, 2, rows[0][0].callback_data, 10)
                prompt = bot.edit_message_text.await_args
                self.assertIn(
                    "не изменится" if lang == "ru" else "unchanged", prompt.args[0]
                )
                self.assertNotIn("erase_mine", [c.args[1] for c in rpc.await_args_list])
                token = (
                    prompt.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
                )
                self.assertTrue(token.startswith("confirm:"))
                await menu(bot, 1, 2, token, 10)
                rpc.assert_awaited_with(2, "erase_mine")
                with self.assertRaises(PermissionError):
                    await menu(bot, 1, 2, token, 10)
