"""Allow the owner to request fixed service actions from the host."""

import asyncio
import logging
import secrets
import time
from pathlib import Path

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from . import health
from .i18n import select, tr
from .ipc import rpc

CONTROL = Path("/var/lib/netsor-control")
_pending = None


def state(name):
    try:
        return (CONTROL / name).read_text().strip()
    except OSError:
        return ""


def check_label(status):
    if status == "current-auto" or (
        status in ("ready", "manual") and not state("staged")
    ):
        status = "current"
    return {
        "checking": tr(
            "Проверяю main и готовлю сборку…", "Checking main and preparing the build…"
        ),
        "current": tr("Установлена последняя версия.", "Already up to date."),
        "ready": tr("Обновление готово.", "Update ready."),
        "manual": tr(
            "Сохранена сборка, подготовленная вручную.",
            "Manually staged build preserved.",
        ),
        "waiting": tr(
            "Для main ещё нет успешной проверки CI.",
            "No successful CI run for main yet.",
        ),
        "changed": tr(
            "Ветка main изменилась. Повторите проверку.", "Main changed. Check again."
        ),
        "installing": tr("Идёт установка…", "Installing…"),
        "updated": tr("Обновление установлено.", "Update installed."),
        "failed": tr(
            "Ошибка обновления. Проверьте журнал VPS.",
            "Update failed. Check the VPS journal.",
        ),
    }.get(status, "—")


def request_check():
    marker = CONTROL / "inbox" / "check"
    if not (CONTROL / "check-status").exists():
        return tr(
            "Обновите служебные скрипты на VPS (scripts/install-tools.sh).",
            "Upgrade the host tools on the VPS (scripts/install-tools.sh).",
        )
    if state("result") == "busy":
        return check_label("installing")
    try:
        marker.mkdir(mode=0o700)
    except FileExistsError:
        pass
    return check_label("checking")


async def report(bot, owner):
    # A root-written terminal status survives a service restart. Acknowledge
    # only after delivery. No message content or target comes from the inbox.
    inbox = CONTROL / "inbox"
    for name in ("check-status", "result"):
        path = CONTROL / name
        if not path.exists():
            continue
        stamp = str(path.stat().st_mtime_ns)
        status = state(name)
        ack = inbox / ("seen-" + name)
        if (
            not status
            or status in ("checking", "installing", "busy")
            or state("inbox/" + ack.name) == stamp
        ):
            continue
        await select(owner)
        text = (
            check_label(status)
            if name == "check-status"
            else {
                "done": tr("NETSOR запущен", "NETSOR started"),
                "rollback": tr(
                    "Восстановлена предыдущая версия", "Previous version restored"
                ),
                "failed": tr(
                    "Сбой операции. Проверьте журнал VPS.",
                    "Operation failed. Check the VPS journal.",
                ),
            }.get(status)
        )
        if text and status not in ("updated", "current-auto"):
            target = state("staged") if status in ("ready", "manual") else ""
            label = (
                tr("Установить ", "Install ") + target
                if target
                else tr("Сервер", "Server")
            )
            button = InlineKeyboardButton(
                text=label, callback_data="prepare:update" if target else "server"
            )
            await bot.send_message(
                owner,
                text + "\n" + state("current"),
                protect_content=True,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
            )
        tmp = inbox / ("." + ack.name + secrets.token_hex(8))
        with tmp.open("x") as stream:
            stream.write(stamp)
        tmp.replace(ack)


async def monitor(bot, owner):
    if not (CONTROL / "current").exists():
        return
    while True:
        try:
            await report(bot, owner)
        except Exception:
            logging.warning("Maintenance notification unavailable")
        await asyncio.sleep(10)


async def panel(uid, owner, op, args, show):
    global _pending
    if uid != owner:
        raise PermissionError
    current = state("current")
    staged = state("staged")
    if op == "server":
        data = await rpc(uid, "metrics")
        summary = "\n\n".join(health.render(page, data) for page in health.PAGES)
        if not current:
            return await show(summary, health.links(), "cfg")
    if not current:
        return await show(
            tr(
                "Управление доступно после установки на VPS.",
                "Server controls require a VPS installation.",
            )
        )
    if op in ("update", "check_status"):
        _pending = None
        if op == "update":
            status = request_check()
        elif (CONTROL / "inbox" / "check").exists():
            status = check_label("checking")
        else:
            status = check_label(state("check-status"))
        rows = [[(tr("↻ Статус проверки", "↻ Check status"), "check_status")]]
        if staged and staged != current:
            rows.insert(
                0, [(tr("⬆️ Установить ", "⬆️ Install ") + staged, "prepare:update")]
            )
        return await show(
            tr("Обновление NETSOR", "NETSOR update") + "\n" + current + "\n\n" + status,
            rows,
            "server",
        )
    if op == "server":
        _pending = None
        rows = [
            [(tr("🔎 Проверить обновления", "🔎 Check for updates"), "update")],
            [(tr("🔄 Перезапустить NETSOR", "🔄 Restart NETSOR"), "prepare:restart")],
        ]
        if staged and staged != current:
            rows.insert(
                0, [(tr("⬆️ Установить ", "⬆️ Install ") + staged, "prepare:update")]
            )
        result = {
            "busy": tr("Выполняется", "In progress"),
            "done": tr("Готово", "Done"),
            "failed": tr(
                "Сбой. Проверьте журнал VPS.", "Failed. Check the VPS journal."
            ),
            "rollback": tr("Восстановлена прошлая версия", "Previous version restored"),
        }.get(state("result"), "—")
        return await show(
            tr(
                f"🛠 Сервер · {state('mode')}\nВерсия {current}\nПоследняя операция · {result}",
                f"🛠 Server · {state('mode')}\nVersion {current}\nLast operation · {result}",
            )
            + "\n"
            + check_label(state("check-status"))
            + "\n\n"
            + summary,
            rows + health.links(),
            "cfg",
        )
    if state("result") == "busy":
        return await show(
            tr("Операция уже выполняется.", "An operation is already running."),
            back="server",
        )
    if op == "prepare" and args in (["restart"], ["update"]):
        action = args[0]
        if action == "update" and (not staged or staged == current):
            raise ValueError
        nonce = secrets.token_hex(12)
        _pending = (nonce, time.monotonic() + 120, action, current, staged)
        prompt = (
            tr("Перезапустить NETSOR?", "Restart NETSOR?")
            if action == "restart"
            else tr(f"Обновить {current} → {staged}?", f"Update {current} → {staged}?")
        )
        return await show(
            prompt
            + tr(
                "\nБот и архив временно остановятся.",
                "\nThe bot and archive will briefly stop.",
            ),
            [[(tr("Подтвердить", "Confirm"), "apply:" + nonce)]],
            "server",
        )
    if op != "apply" or not _pending or args != [_pending[0]]:
        raise PermissionError
    _, deadline, action, version, target = _pending
    _pending = None
    if time.monotonic() > deadline or current != version or staged != target:
        return await show(
            tr("Подтверждение устарело.", "Confirmation expired."), back="server"
        )
    request = (
        CONTROL / "inbox" / ("restart" if action == "restart" else "update-" + target)
    )
    request.mkdir(mode=0o700)
    await show(
        tr(
            "Запрос передан. Проверьте /server через минуту.",
            "Request submitted. Check /server in a minute.",
        ),
        back="server",
    )
