import asyncio
from datetime import UTC, datetime

from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup

from .i18n import select, tr
from .ipc import rpc, settings
from .maintenance import panel
from .records import restore

_restores = {}


async def send_restored(bot, uid, key):
    try:
        await restore(bot, uid, key)
    except Exception:
        try:
            await bot.send_message(
                uid,
                tr(
                    "Запись недоступна. Проверьте права или повторите позже.",
                    "Record unavailable. Check your permissions or try again later.",
                ),
            )
        except Exception:
            return
    finally:
        _restores.pop(uid, None)


def keyboard(rows):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [Button(text=t, callback_data=v) for t, v in row] for row in rows
        ]
    )


def date(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%d.%m.%Y %H:%M UTC")


def home():
    return [
        [(tr("📦 Архив", "📦 Archive"), "list:0:")],
        [(tr("🕒 Временные сообщения", "🕒 Disappearing messages"), "limits")],
        [(tr("👁 Единоразовый просмотр", "👁 View once"), "limits")],
        [
            (tr("⚙️ Настройки", "⚙️ Settings"), "cfg"),
            (tr("🔐 Безопасность", "🔐 Security"), "security"),
        ],
        [(tr("ℹ️ О боте", "ℹ️ About"), "about")],
    ]


def flags():
    return {
        "graphics": tr("♟ Шахматная графика", "♟ Chess diagrams"),
        "deletions": tr("🗑 Удаления", "🗑 Deletions"),
        "edits": tr("✏️ Изменения", "✏️ Edits"),
        "media": tr("📎 Медиа", "📎 Media"),
    }


def notice():
    return tr(
        "NETSOR сохраняет разрешённые сообщения, включая версии до изменения и удаления, и доступные вложения на VPS. Владелец и назначенные им пользователи могут читать архив. В группу поступают зашифрованные файлы. Только тестовые данные. Отзыв согласия — /stop. Удаление своих записей — в личном меню «Архив».",
        "NETSOR saves messages you agree to archive, including earlier versions and available attachments, on a private server. The owner and authorized users can read them. The archive group receives encrypted files. Use synthetic data only. Send /stop to withdraw consent. Delete your own records in Archive in a private chat with the bot.",
    )


HOME = home()
LANG = [("🇷🇺 Русский", "lang:ru"), ("🇬🇧 English", "lang:en")]


async def group(bot, m, owner):
    if not m.from_user or m.sender_chat:
        return
    uid = m.from_user.id
    chat = m.chat.id
    cmd = (m.text or " ").split(" ")[0].split("@")[0]
    if cmd in ("/agree", "/stop"):
        await rpc(uid, "consent", chat=chat, on=cmd == "/agree")
        await bot.send_message(
            chat,
            tr("Согласие зарегистрировано.", "Consent recorded.")
            if cmd == "/agree"
            else tr("Согласие отозвано.", "Consent withdrawn."),
        )
        return
    if cmd not in ("/netsor", "/off", "/destination"):
        return
    if not (await rpc(uid, "status"))["admin"]:
        return
    if (await bot.get_chat_member(chat, uid)).status not in (
        "creator",
        "administrator",
    ):
        return
    if cmd == "/destination" and uid != owner:
        return
    await bot.send_message(
        uid,
        tr(
            f"Подтвердите действие {cmd} для группы {chat}",
            f"Confirm {cmd} for group {chat}",
        ),
        reply_markup=keyboard(
            [
                [(tr("Подтвердить", "Confirm"), f"group:{cmd[1:]}:{chat}")],
                [(tr("Отмена", "Cancel"), "home")],
            ]
        ),
    )


async def menu(bot, owner, uid, action="home", message_id=None):
    info = await rpc(uid, "status")
    root = uid == owner

    async def show(text, rows=None, back="home"):
        layout = list(rows or [])
        if back:
            layout.append([(tr("← Назад", "← Back"), back)])
        if message_id:
            await bot.edit_message_text(
                text, chat_id=uid, message_id=message_id, reply_markup=keyboard(layout)
            )
        else:
            await bot.send_message(uid, text, reply_markup=keyboard(layout))

    op, *args = action.split(":")
    if op == "lang":
        if not args:
            return await show("Язык / Language", [LANG])
        await select(uid, choice=args[0])
        op = "home"
    if op in ("server", "prepare", "apply"):
        return await panel(uid, owner, op, args, show)
    if op == "home":
        if not root:
            return await show(
                tr(f"NETSOR · владелец {owner}\n\n", f"NETSOR · owner {owner}\n\n")
                + notice(),
                [
                    [
                        (tr("Согласен", "I agree"), "consent"),
                        (tr("Отозвать", "Withdraw"), "stop"),
                    ],
                    [(tr("📦 Архив", "📦 Archive"), "list:0:")],
                    LANG,
                ],
                None,
            )
        state = (
            tr("🟢 Подключён", "🟢 Connected")
            if info["connected"]
            else tr("⚪ Отключён", "⚪ Disconnected")
        )
        return await show(
            tr(
                f"🔐 NETSOR · экспериментальная версия\n\nTelegram Business · {state}\nЗаписей {info['count']} · В очереди {info['pending']}\nОшибок кодирования {info['failed']} · Проверить отправку {info['uncertain']}\n\nТолько для синтетических данных.",
                f"🔐 NETSOR · experimental\n\nTelegram Business · {state}\nRecords {info['count']} · Queued {info['pending']}\nEncoding errors {info['failed']} · Check delivery {info['uncertain']}\n\nSynthetic data only.",
            ),
            home() + [LANG],
            None,
        )
    if op in ("consent", "stop"):
        await rpc(uid, "consent", chat=uid, on=op == "consent")
        return await show(
            tr(
                f"Согласие сохранено. Ваш ID {uid}.",
                f"Consent recorded. Your ID is {uid}.",
            )
            if op == "consent"
            else tr("Согласие отозвано.", "Consent withdrawn.")
        )
    if op == "group" and info["admin"]:
        command, raw = args
        chat = int(raw)
        if chat >= 0 or (await bot.get_chat_member(chat, uid)).status not in (
            "creator",
            "administrator",
        ):
            raise PermissionError
        if command == "destination" and root:
            await bot.send_message(
                chat,
                tr(
                    "🔐 Группа назначена для зашифрованного архива NETSOR.",
                    "🔐 This group will receive encrypted NETSOR archives.",
                ),
            )
            await rpc(uid, "destination", chat=chat)
        elif command in ("netsor", "off"):
            await bot.send_message(
                chat,
                notice()
                + tr("\nДля участия отправьте /agree.", "\nSend /agree to opt in.")
                if command == "netsor"
                else tr(
                    "Сбор NETSOR остановлен.", "NETSOR has stopped collecting messages."
                ),
            )
            await rpc(uid, "source", chat=chat, on=command == "netsor")
        return await show(tr("Настройка группы сохранена.", "Group settings saved."))
    if op == "list":
        offset = int(args[0])
        event = args[1]
        rows = [
            [
                (tr("🗑 Удалённые", "🗑 Deleted"), "list:0:deleted"),
                (tr("✏️ Изменённые", "✏️ Edited"), "list:0:edited"),
            ]
        ]
        rows.append(
            [
                (tr("🖼 Медиа", "🖼 Media"), "list:0:media"),
                (tr("🔎 Дата и чат", "🔎 Date and chat"), "filters"),
            ]
        )
        query = {}
        if event.startswith("chat="):
            query["chat"] = int(event[5:])
        elif event.startswith("date="):
            query["date"] = event[5:]
        elif event == "media":
            query["media"] = True
        else:
            query["event"] = event
        entries = (await rpc(uid, "list", offset=offset, **query))["rows"]
        for key, chat, ts, kind, ready, mine in entries[:5]:
            rows.append(
                [(f"{'📦' if ready else '⏳'} {date(ts)} · {key[:6]}", "item:" + key)]
            )
        if len(entries) > 5:
            rows.append([(tr("Далее →", "Next →"), f"list:{offset + 5}:{event}")])
        if offset:
            rows.append([(tr("← Ранее", "← Previous"), f"list:{offset - 5}:{event}")])
        return await show(
            tr("📦 Архив · поиск через /find ID", "📦 Archive · search with /find ID"),
            rows,
        )
    if op == "filters":
        return await show(
            tr(
                "Отправьте /date ГГГГ-ММ-ДД для поиска по дате UTC или /chat ID для выбора диалога.",
                "Send /date YYYY-MM-DD to search by UTC date or /chat ID to select a conversation.",
            ),
            back="list:0:",
        )
    if op == "item":
        key = args[0]
        entries = (await rpc(uid, "list", id=key))["rows"]
        if not entries:
            return await show(tr("Запись недоступна.", "Record unavailable."))
        _, chat, ts, kind, ready, mine = entries[0]
        rows = []
        if ready:
            rows.append([(tr("🔓 Восстановить", "🔓 Restore"), "ask:restore:" + key)])
        if mine or root:
            rows.append([(tr("Удалить", "Delete"), "ask:erase:" + key)])
        return await show(
            tr(f"{key}\nЧат {chat} · {date(ts)}", f"{key}\nChat {chat} · {date(ts)}"),
            rows,
            "list:0:",
        )
    if op == "ask":
        return await show(
            tr("Подтвердите действие ", "Confirm ")
            + {
                "restore": tr("восстановления", "restoration"),
                "erase": tr("удаления", "deletion"),
                "grant": tr("изменения доступа", "permission changes"),
                "source": tr("изменения источника", "source changes"),
                "retry": tr("повторной отправки", "resending"),
                "set": tr("изменения настроек", "settings changes"),
            }.get(args[0], "")
            + ". "
            + {
                "restore": tr(
                    "Открытые данные будут отправлены в этот чат Telegram.",
                    "The decrypted content will be sent to this Telegram chat.",
                ),
                "erase": tr(
                    "Запись и ключ будут удалены.",
                    "The record and key will be deleted.",
                ),
                "retry": tr(
                    "Возможна повторная публикация.", "This may create a duplicate."
                ),
                "grant": (
                    tr("Выдать доступ", "Grant access")
                    if args[-1] == "1"
                    else tr("Отозвать доступ", "Revoke access")
                )
                + tr(
                    f" · пользователь {args[1]} · чат или роль {args[2] if len(args) > 2 else ''}",
                    f" · user {args[1]} · chat or role {args[2] if len(args) > 2 else ''}",
                ),
                "source": (
                    tr("Включить", "Enable")
                    if args[-1] == "1"
                    else tr("Остановить", "Stop")
                )
                + tr(f" сбор для {args[1]}", f" collection for {args[1]}"),
                "set": (
                    tr(
                        "Срок хранения, дней. Старые записи будут удалены — ",
                        "Retention in days. Older records will be deleted — ",
                    )
                    if args[1] == "retention_days"
                    else tr("Порог Markdown — ", "Markdown threshold — ")
                )
                + args[-1],
            }.get(args[0], " ".join(args[1:])),
            [[(tr("Подтвердить", "Confirm"), ":".join(args))]],
        )
    if op == "restore":
        if uid in _restores or len(_restores) >= 2:
            return await show(
                tr(
                    "Уже идёт восстановление. Повторите позже.",
                    "Restoration in progress. Try again later.",
                )
            )
        await show(
            tr(
                "Запрошено восстановление. Доступ проверяется.",
                "Restoration requested. Checking permissions.",
            )
        )
        _restores[uid] = asyncio.create_task(send_restored(bot, uid, args[0]))
        return
    if op == "erase":
        await rpc(uid, "erase", id=args[0])
        return await show(tr("Запись удалена.", "Record deleted."))
    if not root:
        raise PermissionError
    if op == "limits":
        return await show(
            tr(
                "Самоуничтожающийся контент и одноразовые медиа исключены. Обход ограничений Telegram отключён.",
                "Self-destructing content and view-once media are excluded. Telegram restrictions apply.",
            )
        )
    if op == "about":
        return await show(
            tr(
                "NETSOR · alpha\nЛичный архив Telegram Business. Shachofen V2 экспериментален. Независимый аудит не подтверждён.",
                "NETSOR · alpha\nPersonal Telegram Business archive. Shachofen V2 is experimental. No independent audit has been confirmed.",
            )
        )
    if op == "security":
        return await show(
            tr(
                "🔐 Управление доступом\n/grant ID ЧАТ — разрешить расшифровку\n/revoke ID ЧАТ — отозвать\nИспользуйте 0 вместо чата для роли администратора групп. Эта роль не открывает архив.",
                "🔐 Access control\n/grant ID CHAT — allow decryption\n/revoke ID CHAT — revoke access\nUse 0 for CHAT to manage the group administrator role. This role alone does not grant archive access.",
            )
        )
    if op == "grant":
        await rpc(
            uid, "grant", target=int(args[0]), chat=int(args[1]), on=args[2] == "1"
        )
        return await show(tr("Права обновлены.", "Permissions updated."))
    if op == "source":
        await rpc(uid, "source", chat=int(args[0]), on=args[1] == "1")
        op = "sources"
        args = ["0"]
    if op == "sources":
        offset = int(args[0])
        sources = (await rpc(uid, "sources", offset=offset))["rows"]
        rows = [
            [
                (
                    tr(
                        f"{'🟢' if active else '⚪'} {chat} {'· нет согласия' if chat > 0 and not consent else ''}",
                        f"{('🟢' if active else '⚪')} {chat} {'· no consent' if chat > 0 and not consent else ''}",
                    ),
                    f"ask:source:{chat}:{int(not active)}",
                )
            ]
            for chat, active, consent in sources
        ]
        if len(sources) == 10:
            rows.append([(tr("Далее →", "Next →"), f"sources:{offset + 10}")])
        return await show(
            tr(
                "Нажмите для переключения. Собеседник должен открыть бота и подтвердить согласие. Группы подключаются через /netsor.",
                "Tap to toggle. Your contact must open the bot and confirm consent. Use /netsor to connect groups.",
            ),
            rows,
            "cfg",
        )
    if op == "retry":
        await rpc(uid, "retry", id=args[0])
        return await show(tr("Передано в очередь.", "Queued."))
    if op == "jobs":
        return await show(
            tr(
                "Сначала проверьте наличие файла в группе.",
                "Check the archive group for the file before retrying.",
            ),
            [
                [(key, "ask:retry:" + key)]
                for key in (await rpc(uid, "uncertain"))["ids"]
            ],
            "cfg",
        )
    if op in ("cfg", "set"):
        cfg = await settings(uid, (args[0], int(args[1])) if op == "set" else None)
        rows = [
            [(f"{label} {'●' if cfg[k] else '○'}", f"set:{k}:{int(not cfg[k])}")]
            for k, label in flags().items()
        ]
        rows.append([(tr("🛠 Сервер", "🛠 Server"), "server")])
        rows.extend(
            [
                [(tr("👤 Диалоги и группы", "👤 Chats and groups"), "sources:0")],
                [(tr("Проверить отправки", "Check deliveries"), "jobs")],
            ]
        )
        return await show(
            tr(
                f"⚙️ Настройки\nГруппа {info['destination'] or 'не задана'} · /destination в группе\nХранение {cfg['retention_days']} дн. · /days число\nMarkdown от {cfg['markdown_threshold']} · /threshold число",
                f"⚙️ Settings\nGroup {info['destination'] or 'unset'} · /destination in the group\nRetention {cfg['retention_days']} days · /days number\nMarkdown from {cfg['markdown_threshold']} · /threshold number",
            ),
            rows,
        )
    raise ValueError


def command(text):
    cmd, *args = (text or "").split() or [""]
    if cmd == "/server":
        return "server"
    if cmd == "/language":
        return "lang"
    if cmd == "/chat" and args:
        return f"list:0:chat={int(args[0])}"
    if cmd == "/date" and args:
        return (
            "list:0:date=" + datetime.strptime(args[0], "%Y-%m-%d").date().isoformat()
        )
    if cmd == "/stop":
        return "stop"
    if cmd in ("/grant", "/revoke") and len(args) == 2:
        return f"ask:grant:{int(args[0])}:{int(args[1])}:{int(cmd == '/grant')}"
    if cmd in ("/days", "/threshold") and args:
        return f"ask:set:{'retention_days' if cmd == '/days' else 'markdown_threshold'}:{int(args[0])}"
    if cmd in ("/start", "/find") and args and len(args[0]) == 24:
        return "item:" + args[0]
    return "home"
