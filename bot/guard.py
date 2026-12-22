"""Short-lived private UI state. Callback payloads never contain PIN digits."""

import asyncio
import secrets
from dataclasses import dataclass, field
from time import monotonic

from .i18n import tr
from .ipc import rpc


@dataclass
class Entry:
    mode: str
    digits: str = field(default="", repr=False)
    first: str = field(default="", repr=False)
    buttons: dict = field(default_factory=dict, repr=False)


_entries = {}
_pending = {}


def _expire(store, uid, value, ttl=120):
    def clear():
        if store.get(uid) is value:
            store.pop(uid, None)

    asyncio.get_running_loop().call_later(ttl, clear)


def confirmation(uid, action):
    token = secrets.token_urlsafe(16)
    item = (token, monotonic() + 120, action)
    _pending[uid] = item
    _expire(_pending, uid, item)
    return "confirm:" + token


def is_dialog_confirmation(uid, data):
    item = _pending.get(uid)
    return bool(
        item
        and data == "confirm:" + item[0]
        and item[1] >= monotonic()
        and item[2] in ("set:dialog:0", "set:dialog:1")
    )


def consume(uid, token):
    item = _pending.get(uid)
    if not item or item[0] != token or item[1] < monotonic():
        raise PermissionError
    del _pending[uid]
    return item[2]


def cancel(uid):
    _prompts.pop(uid, None)
    form = _entries.pop(uid, None)
    if form:
        form.digits = form.first = ""
        form.buttons.clear()
    _pending.pop(uid, None)


async def keypad(uid, op, args, show):
    if op == "pin":
        if args not in (["set"], ["unlock"], ["remove"]):
            raise ValueError
        cancel(uid)
        form = Entry(args[0])
        _entries[uid] = form
        _expire(_entries, uid, form)
    else:
        form = _entries.get(uid)
        if not form or len(args) != 1 or args[0] not in form.buttons:
            raise PermissionError
        key = form.buttons[args[0]]
        form.buttons.clear()
        if key == "back":
            form.digits = form.digits[:-1]
        else:
            form.digits += key
        if len(form.digits) == 6:
            if form.mode == "set" and not form.first:
                form.first, form.digits = form.digits, ""
            else:
                _entries.pop(uid, None)
                if form.mode == "set" and form.first != form.digits:
                    return await show(
                        tr(
                            "PIN не совпал. Начните заново.",
                            "PINs did not match. Start again.",
                        )
                    )
                method = {
                    "set": "pin_set",
                    "remove": "pin_remove",
                    "unlock": "pin_verify",
                }[form.mode]
                code = form.digits
                form.first = form.digits = ""
                result = await rpc(uid, method, code=code)
                if not result["ok"]:
                    wait = result["wait"]
                    return await show(
                        tr(f"Повторите через {wait} с.", f"Try again in {wait}s.")
                        if wait
                        else tr("Неверный PIN.", "Incorrect PIN.")
                    )
                return await show(
                    {
                        "set": tr(
                            "PIN включён. Автоблокировка через 5 минут.",
                            "PIN enabled. Auto-lock after 5 minutes.",
                        ),
                        "remove": tr("PIN отключён.", "PIN disabled."),
                        "unlock": tr("🔓 Архив открыт.", "🔓 Archive unlocked."),
                    }[form.mode],
                    back="home",
                )

    def button(label, key):
        token = secrets.token_urlsafe(12)
        form.buttons[token] = key
        return label, "key:" + token

    rows = [
        [button(str(i), str(i)) for i in range(start, start + 3)] for start in (1, 4, 7)
    ]
    rows.append(
        [button("⌫", "back"), button("0", "0"), (tr("Отмена", "Cancel"), "home")]
    )
    prompt = {
        "set": tr("Повторите PIN", "Repeat your PIN")
        if form.first
        else tr("Создайте отдельный PIN из 6 цифр", "Choose a unique 6-digit PIN"),
        "remove": tr("Введите PIN для отключения", "Enter your PIN to disable it"),
        "unlock": tr("Введите PIN", "Enter your PIN"),
    }[form.mode]
    hint = tr(
        "Используйте кнопки. Не вводите код Telegram.",
        "Use the buttons. Never use your Telegram login code.",
    )
    return await show(
        f"🔐 {prompt}\n\n"
        + ("● " * len(form.digits))
        + ("○ " * (6 - len(form.digits)))
        + "\n\n"
        + hint,
        rows,
        None,
    )


_prompts = {}


def prompt(uid, action):
    item = (action, monotonic() + 120)
    _prompts[uid] = item
    _expire(_prompts, uid, item)


def take_prompt(uid):
    item = _prompts.pop(uid, None)
    if item and item[1] >= monotonic():
        return item[0]
