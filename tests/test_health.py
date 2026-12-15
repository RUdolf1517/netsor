import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot import health, recovery
from bot.i18n import language
from bot.menu import command, menu


class Health(unittest.IsolatedAsyncioTestCase):
    async def test_owner_only_and_pin(self):
        for page in health.PAGES:
            self.assertEqual(command("/" + page), page)
            bot = AsyncMock()
            with patch("bot.menu.rpc", new_callable=AsyncMock) as call:
                call.return_value = {"locked": False}
                with self.assertRaises(PermissionError):
                    await menu(bot, 1, 2, page)
                call.return_value = {"locked": True}
                await menu(bot, 1, 1, page)
                self.assertFalse(any(c.args[1] == "metrics" for c in call.await_args_list))

    async def test_pages(self):
        from collections import defaultdict

        data = defaultdict(int, engine="demo", protocol=2, codec=True)
        for lang in ("en", "ru"):
            language.set(lang)
            for page in health.PAGES:
                bot = AsyncMock()
                with patch("bot.menu.rpc", new_callable=AsyncMock, return_value=data):
                    await menu(bot, 1, 1, page)
                args = bot.send_message.await_args
                self.assertTrue(args.kwargs["protect_content"])
                self.assertIn("·", args.args[1])

    def test_backup_budget(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch.dict(os.environ, NETSOR_BACKUP_QUOTA_MIB="1", NETSOR_MIN_FREE_MIB="0"):
                recovery.backup_space(root, 1024)
                with self.assertRaises(OSError):
                    recovery.backup_space(root, 1048577)
            with patch.dict(os.environ, NETSOR_MIN_FREE_MIB="99999999999"):
                with self.assertRaises(OSError):
                    recovery.backup_space(root, 1)
