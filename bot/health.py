"""Owner-only status panels. No chat identifiers or message contents."""

import asyncio
import logging
import time
from datetime import UTC, datetime

from .i18n import select, tr
from .ipc import rpc

PAGES = ("health", "queue", "diagnostics")


def mib(value):
    return "—" if value is None else f"{value / 1048576:.1f} MiB"


def render(page, data):
    if page == "health":
        quota = mib(data["quota"]) if data["quota"] else tr("без лимита", "unlimited")
        status = tr("Мало места", "Low space") if data["pressure"] else "OK"
        backup = "—"
        if data.get("backup"):
            backup = datetime.fromtimestamp(data["backup"], UTC).strftime("%Y-%m-%d %H:%M UTC")
        return "\n".join([
            tr("Ресурсы", "Resources") + f" · {status}",
            f"SQLite · {mib(data['db'])} + {mib(data['wal'])} WAL",
            tr("Лимит", "Budget") + f" · {quota}",
            tr("Доступно на диске", "Free disk") + f" · {mib(data['free'])}",
            tr("Для кодека", "Codec scratch") + f" · {mib(data['scratch'])}",
            tr("Память движка", "Engine RSS") + f" · {mib(data['rss'])}",
            tr("Проверенная копия", "Verified backup") + f" · {backup}",
        ])
    if page == "queue":
        lines = [
            tr("Входящие", "Incoming") + f" · {data['inbox']}",
            tr("Сбой или результат неизвестен", "Failed or uncertain") + f" · {data['lost']}",
            tr("Кодирование", "Encoding") + f" · {data['pending']}",
            tr("Старейшая задача, сек", "Oldest job, sec") + f" · {data['age']}",
            tr("Готово за 5 мин", "Completed in 5 min") + f" · {data['completed_5m']}",
            tr("Ошибки кодирования", "Encoding failures") + f" · {data['failed']}",
            tr("К отправке", "Awaiting delivery") + f" · {data['ready']}",
            tr("Проверить доставку", "Check delivery") + f" · {data['uncertain']}",
            tr("На удаление", "Awaiting deletion") + f" · {data['cleanup']}",
        ]
        if data.get("blocked"):
            lines.append(tr("⚠️ Сбой чтения. Откройте /inbox", "⚠️ Unreadable update. Open /inbox"))
        if data["stalled"]:
            lines.append(tr("⚠️ Проверьте очередь кодека", "⚠️ Check the codec queue"))
        return "\n".join(lines)
    codec = "OK" if data["codec"] else tr("недоступен", "unavailable")
    if data.get("helper") is False:
        codec = tr("проверьте установку netsor-v2", "check netsor-v2 installation")
    return "\n".join([
        f"NETSOR · {data['engine']}",
        f"RPC · v{data['protocol']}",
        f"Shachofen · {codec}",
        tr("Ошибки RPC с запуска", "RPC errors since start") + f" · {data['errors']}",
        tr("Неопределённые доставки", "Unconfirmed deliveries") + f" · {data['uncertain']}",
        tr("Нехватка места", "Storage pressure") + " · " + (
            tr("да", "yes") if data["pressure"] else tr("нет", "no")
        ),
    ])


def links():
    return [[
        (tr("Ресурсы", "Health"), "health"),
        (tr("Очередь", "Queue"), "queue"),
        (tr("Диагностика", "Diagnostics"), "diagnostics"),
    ]]


async def monitor(bot, owner):
    next_alert = 0
    while True:
        try:
            if time.monotonic() >= next_alert and (await rpc(owner, "alarm"))["attention"]:
                next_alert = time.monotonic() + 1800
                await select(owner)
                await bot.send_message(
                    owner,
                    tr(
                        "NETSOR требует внимания. Проверьте /health и /queue.",
                        "NETSOR needs attention. Check /health and /queue.",
                    ),
                    protect_content=True,
                )
        except Exception:
            logging.warning("Health monitor unavailable")
        await asyncio.sleep(60)
