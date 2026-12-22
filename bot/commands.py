"""Private Telegram command list and shortcuts to the existing archive panels."""

import asyncio
import logging
import re

from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from .i18n import tr

CATALOG = (
    ("start", "Главное меню", "Main menu"),
    ("archive", "Доступные записи", "Accessible records"),
    ("help", "Как пользоваться", "How to use"),
    ("privacy", "Политика конфиденциальности", "Privacy policy"),
)

PUBLIC = {"/" + name for name, *_ in CATALOG}
SHORTCUTS = {
    "/help": "help",
    "/archive": "list:0:",
    "/privacy": "privacy",
    "/edited": "list:0:edited",
    "/deleted": "list:0:deleted",
    "/media": "list:0:media",
    "/calendar": "calendar:today",
    "/id": "my_id",
}


def history(args):
    if len(args) == 1 and re.fullmatch("[0-9a-fA-F]{24}", args[0]):
        return "history:0:" + args[0].lower()
    return "history_help"


def help_text():
    return "\n".join(f"/{name} — {tr(ru, en)}" for name, ru, en in CATALOG)


async def register(bot):
    scope = BotCommandScopeAllPrivateChats()
    for lang in (None, "ru", "en"):
        try:
            async with asyncio.timeout(10):
                current = await bot.get_my_commands(scope=scope, language_code=lang)
                commands = [
                    BotCommand(command=name, description=ru if lang == "ru" else en)
                    for name, ru, en in CATALOG
                ]
                if commands != current:
                    await bot.set_my_commands(commands, scope=scope, language_code=lang)
        except Exception:
            logging.warning(
                "Private command menu unavailable for %s", lang or "default"
            )
