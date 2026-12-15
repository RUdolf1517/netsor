"""Allow the owner to request fixed service actions from the host."""

import secrets
import time
from pathlib import Path

from . import health
from .i18n import tr
from .ipc import rpc

CONTROL = Path("/var/lib/netsor-control")
_pending = None


def state(name):
    try:
        return (CONTROL / name).read_text().strip()
    except OSError:
        return ""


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
    if op == "server":
        _pending = None
        rows = [
            [(tr("🔄 Перезапустить NETSOR", "🔄 Restart NETSOR"), "prepare:restart")]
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
            ) + "\n\n" + summary,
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
