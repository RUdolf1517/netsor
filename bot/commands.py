"""Private Telegram command list and shortcuts to the existing archive panels."""

import asyncio
import logging
import re

from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from .i18n import tr

# Command, panel action, argument hint, Russian description, English description.
CATALOG = (
    ("help", "help", "", "Список команд", "List commands"),
    ("start", None, "", "Главное меню", "Main menu"),
    ("archive", "list:0:", "", "Доступные записи", "Accessible records"),
    ("search", None, " TEXT", "Поиск по тексту и меткам", "Search text and tags"),
    ("tag", None, " ID LABEL", "Личная метка записи", "Tag a record"),
    ("erase_mine", None, "", "Удалить мои сообщения", "Erase my messages"),
    ("edited", "list:0:edited", "", "Изменённые сообщения", "Edited messages"),
    ("deleted", "list:0:deleted", "", "Удалённые сообщения", "Deleted messages"),
    ("media", "list:0:media", "", "Записи с вложениями", "Records with attachments"),
    ("calendar", "calendar:today", "", "Выбрать дату в UTC", "Choose a date in UTC"),
    ("history", None, " ID", "История версий по ID записи", "Version history by record ID"),
    ("find", None, " ID", "Найти запись по ID", "Find a record by ID"),
    ("date", None, " YYYY-MM-DD", "Записи за дату в UTC", "Records by date in UTC"),
    ("chat", None, " CHAT_ID", "Записи диалога", "Records by chat"),
    ("id", "my_id", "", "Мой Telegram ID", "My Telegram ID"),
    ("privacy", "privacy", "", "Сбор и удаление данных", "Collection and erasure"),
    ("security", None, "", "Безопасность", "Security settings"),
    ("lock", None, "", "Заблокировать доступ по PIN", "Lock PIN-protected access"),
    ("language", None, "", "Сменить язык", "Change language"),
    ("stop", None, "", "Отозвать согласие для этого чата", "Withdraw consent for this chat"),
)

SHORTCUTS = {"/" + name: action for name, action, *_ in CATALOG if action}


def history(args):
    if len(args) == 1 and re.fullmatch("[0-9a-fA-F]{24}", args[0]):
        return "history:0:" + args[0].lower()
    return "history_help"


def help_text():
    return "\n".join(
        f"/{name}{hint} — {tr(ru, en)}" for name, _, hint, ru, en in CATALOG
    )


async def register(bot):
    scope = BotCommandScopeAllPrivateChats()
    names = {row[0] for row in CATALOG}
    for lang in (None, "ru", "en"):
        try:
            async with asyncio.timeout(10):
                current = await bot.get_my_commands(scope=scope, language_code=lang)
                commands = [
                    BotCommand(command=name, description=ru if lang == "ru" else en)
                    for name, _, _, ru, en in CATALOG
                ]
                commands.extend(item for item in current if item.command not in names)
                if len(commands) > 100:
                    logging.warning("Private command menu full; keeping existing commands")
                elif commands != current:
                    await bot.set_my_commands(commands, scope=scope, language_code=lang)
        except Exception:
            logging.warning("Private command menu unavailable for %s", lang or "default")
