import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from bot.commands import register
from bot.i18n import language
from bot.menu import command, menu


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
                patch("bot.panels.rpc", new_callable=AsyncMock, return_value={"rows": []}) as rpc,
            ):
                await menu(AsyncMock(), 1, 23, command(cmd))
                op = "history" if "id" in query else "list"
                rpc.assert_awaited_once_with(23, op, offset=0, **query)
        self.assertEqual(command("/calendar"), "calendar:today")
        for text in ("/history", "/history abc", "/history " + ":" * 24):
            self.assertEqual(command(text), "history_help")

    async def test_help_and_privacy(self):
        with patch("bot.menu.rpc", new_callable=AsyncMock, return_value={}) as rpc:
            for lang, label in [("ru", "Доступные записи"), ("en", "Accessible records")]:
                language.set(lang)
                for text, expected in [("/help", label), ("/id", "2345"), ("/privacy", "/stop")]:
                    bot = AsyncMock()
                    await menu(bot, 1, 2345, command(text))
                    reply = bot.send_message.await_args
                    self.assertIn(expected, reply.args[1])
                    self.assertNotIn("/server", reply.args[1])
                    self.assertTrue(reply.kwargs["protect_content"])
            self.assertTrue(all(c.args[1] in ("status", "pin_state") for c in rpc.await_args_list))

    async def test_locked(self):
        with (
            patch("bot.menu.rpc", new_callable=AsyncMock, return_value={"locked": True}),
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
            self.assertIn("custom", names)
            self.assertIn("archive", names)
            self.assertNotIn("health", names)
            self.assertEqual(len(names), len(set(names)))
        bot.get_my_commands.side_effect = [c.args[0] for c in calls]
        bot.set_my_commands.reset_mock()
        await register(bot)
        bot.set_my_commands.assert_not_awaited()
