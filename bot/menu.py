import asyncio
from datetime import UTC, datetime

from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup

from . import commands, guard, health, panels
from .i18n import select, tr
from .ipc import rpc, settings
from .maintenance import panel
from .records import export_dialog, restore

_restores = {}


async def send_restored(bot, uid, key, dialog=False):
    try:
        if dialog:
            return await export_dialog(bot, uid, int(key))
        await restore(bot, uid, key)
    except Exception as exc:
        try:
            if isinstance(exc, OverflowError):
                return await bot.send_message(
                    uid,
                    tr(
                        "Диалог превышает лимит файла Telegram.",
                        "Dialog exceeds the Telegram file limit.",
                    ),
                )
            if isinstance(exc, BlockingIOError):
                return await bot.send_message(
                    uid,
                    tr(
                        "Лимит расшифровок. Повторите через минуту.",
                        "Restore limit reached. Try in a minute.",
                    ),
                )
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
        [(tr("💬 Полные диалоги", "💬 Full dialogs"), "dialogs:0")],
        [(tr("🗑 Удалённые сообщения", "🗑 Deleted messages"), "list:0:")],
        [
            (tr("⚙️ Настройки", "⚙️ Settings"), "cfg"),
            (tr("🔐 Безопасность", "🔐 Security"), "security"),
        ],
    ]


def flags():
    return {
        "graphics": tr("♟ Шахматная графика", "♟ Chess diagrams"),
        "deletions": tr("🗑 Удаления", "🗑 Deletions"),
        "dialog": tr("📚 Полные диалоги", "📚 Full dialogs"),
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
                [
                    (
                        tr("Подтвердить", "Confirm"),
                        guard.confirmation(uid, f"group:{cmd[1:]}:{chat}"),
                    )
                ],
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
                text,
                chat_id=uid,
                message_id=message_id,
                reply_markup=keyboard(layout),
                disable_web_page_preview=True,
            )
        else:
            await bot.send_message(
                uid,
                text,
                reply_markup=keyboard(layout),
                protect_content=True,
                disable_web_page_preview=True,
            )

    op, *args = action.split(":")
    if op == "lang":
        if not args:
            return await show("Язык / Language", [LANG])
        await select(uid, choice=args[0])
        op = "home"
    if op == "noop":
        return
    if op == "stop":
        guard.cancel(uid)
        await rpc(uid, "consent", chat=uid, on=False)
        return await show(
            tr(
                "Сбор для вашего диалога остановлен.",
                "Collection for your chat has stopped.",
            )
        )
    if op == "lock":
        guard.cancel(uid)
        await rpc(uid, "lock")
    pin = await rpc(uid, "pin_state")
    if op == "home":
        guard.cancel(uid)
    if op in ("pin", "key"):
        if pin.get("wait"):
            return await show(
                tr(
                    "Слишком много попыток. Осталось секунд: ",
                    "Too many attempts. Seconds remaining: ",
                )
                + str(pin["wait"])
            )
        return await guard.keypad(uid, op, args, show)
    if pin.get("locked"):
        guard.cancel(uid)
        return await show(
            tr("🔒 NETSOR · доступ заблокирован", "🔒 NETSOR · access locked"),
            [[(tr("Открыть по PIN", "Unlock with PIN"), "pin:unlock")], LANG],
            None,
        )
    if pin.get("enabled"):
        await rpc(uid, "interactive")
    if op == "help":
        return await show(
            commands.help_text(),
            [
                [
                    (tr("📦 Архив", "📦 Archive"), "list:0:"),
                    (tr("Конфиденциальность", "Privacy"), "privacy"),
                ]
            ],
        )
    if op == "my_id":
        return await show(tr("Ваш Telegram ID", "Your Telegram ID") + f" · {uid}")
    if op == "privacy":
        return await show(
            tr(
                "По умолчанию входящие хранятся в зашифрованном буфере до 24 часов. В архив попадают удалённые входящие. Режим полных диалогов сохраняет обе стороны и правки для выгрузки владельцем. "
                "Расшифровка доступна владельцу и тем, кому он выдал доступ к чату. "
                "Восстановленные файлы передаются через Telegram.\n\n"
                "Чтобы удалить свою запись, откройте /archive и выберите её. "
                "Команда /stop останавливает сбор в этом чате. Ранее сохранённые "
                "записи остаются до удаления или истечения срока хранения. "
                "В резервных копиях они могут храниться дольше.",
                "Incoming messages are buffered encrypted for up to 24 hours by default. Deleted incoming messages enter the archive. Full dialogs retain both sides and edits for owner export. "
                "The owner and readers they authorize for the chat can decrypt them. "
                "Restored files pass through Telegram.\n\n"
                "To erase your own record, select it in /archive. "
                "Use /stop to stop collection in this chat. Earlier records remain "
                "until erased or expired. Backups may retain them longer.",
            ),
            [[(tr("📦 Архив", "📦 Archive"), "list:0:")]],
        )
    if op == "history_help":
        return await show(
            tr(
                "Откройте запись в /archive и скопируйте её ID. Затем отправьте /history ID.",
                "Open a record in /archive and copy its ID. Then send /history ID.",
            )
        )
    if op in health.PAGES:
        if not root:
            raise PermissionError
        data = await rpc(uid, "metrics")
        links = health.links()
        if op == "queue":
            links.append([(tr("Входящие события", "Incoming events"), "inbox")])
        return await show(health.render(op, data), links, "server")
    if op in ("server", "prepare", "apply"):
        return await panel(uid, owner, op, args, show)
    if op == "confirm":
        op, *args = guard.consume(uid, args[0]).split(":")
    elif op in (
        "group",
        "retrydelete",
        "dialog",
        "restore",
        "erase",
        "grant",
        "source",
        "retry",
        "set",
        "enable",
    ):
        raise PermissionError
    if op == "retrydelete" and root:
        outcome = await rpc(uid, "inbox_retry_deletion", seq=int(args[0]))
        return await show(
            tr("Событие снова в очереди.", "Event queued again.")
            if outcome["queued"]
            else tr(
                "Событие уже обработано или срок повтора истёк.",
                "Already handled or expired.",
            ),
            back="inbox",
        )
    if op == "inbox" and root:
        data = await rpc(uid, "inbox_status")
        counts = dict(data["rows"])
        lines = [tr("Входящие события · 48 часов", "Incoming events · 48 hours")]
        for state, label in [
            ("pending", tr("В очереди", "Pending")),
            ("failed", tr("Ошибки", "Failed")),
            ("claimed", tr("Команды без подтверждения", "Unconfirmed commands")),
        ]:
            lines.append(f"{label} · {counts.get(state, 0)}")
        if data.get("stalled"):
            created, attempts = data["stalled"]
            lines.append(
                tr("Первый сбойный запрос", "Oldest retrying event")
                + f" · {date(created)} · ×{attempts}"
            )
        if data["deferred"]:
            lines.append(
                tr("Отложена очистка группы", "Group cleanup deferred")
                + f" · {data['deferred']} · /retrycleanup"
            )
        rows = []
        if data.get("deletions"):
            lines.append(
                tr(
                    "\nВыберите событие удаления для повторной обработки.",
                    "\nSelect a deletion event to retry.",
                )
            )
            for seq, created in data["deletions"]:
                rows.append([(f"↻ {date(created)} · #{seq}", f"ask:retrydelete:{seq}")])
        return await show("\n".join(lines), rows, "queue")
    if op == "enable" and root:
        await rpc(uid, "enable")
        return await show(
            tr(
                "✅ Архив включён для всех доступных личных диалогов. Бот ничего не отправляет собеседникам.",
                "✅ Archive enabled for all available private chats. The bot will not message your contacts.",
            ),
            [[(tr("Открыть архив", "Open archive"), "list:0:")]],
        )
    if op == "home":
        if not root:
            rows = [[(tr("📦 Мои записи", "📦 My records"), "list:0:")]]
            if info.get("admin") or info.get("reader") or pin.get("enabled"):
                rows.append([(tr("🔐 Безопасность", "🔐 Security"), "security")])
            rows.append([(tr("Команды", "Commands"), "help")])
            rows.append(LANG)
            return await show(
                tr(
                    f"♞ NETSOR · личный кабинет\nВаш ID {uid}\n\nДоступ к расшифровке выдаёт владелец. Остановить сбор для вашего диалога — /stop.",
                    f"♞ NETSOR · Private area\nYour ID {uid}\n\nThe owner controls decryption access. Use /stop to opt out of collection for your chat.",
                ),
                rows,
                None,
            )
        cfg = await settings(uid)
        rows = home()
        lines = ["NETSOR", ""]
        if not info.get("connected"):
            lines.append(
                tr(
                    "Подключите бота в Telegram Business.",
                    "Connect the bot in Telegram Business.",
                )
            )
        if not info.get("enabled"):
            rows.insert(0, [(tr("Включить архив", "Enable archiving"), "ask:enable")])
            lines.append(
                tr("Архивирование ещё не включено.", "Archiving has not been enabled.")
            )
        if info.get("enabled") and info.get("connected"):
            lines.append(
                tr(
                    "💬 Сохраняю обе стороны переписки на сервере.",
                    "💬 Saving both sides of conversations on the server.",
                )
                if cfg["dialog"]
                else tr("💬 Полные диалоги выключены.", "💬 Full dialogs are off.")
            )
            if cfg["dialog"]:
                lines.append(
                    tr(
                        "Чтобы получить файл здесь, выберите диалог ниже.",
                        "Choose a dialog below to receive its file here.",
                    )
                )
            lines += [
                "",
                tr("🗑 Удалённые входящие", "🗑 Deleted incoming messages")
                + " · "
                + str(info["count"]),
            ]
            if not cfg["deletions"]:
                lines.append(
                    tr(
                        "Сохранение удалённых выключено.",
                        "Saving deleted messages is off.",
                    )
                )
            elif info["destination"]:
                lines.append(
                    tr(
                        "В группу отправляю только зашифрованные записи об удалениях.",
                        "Only encrypted deletion records go to the group.",
                    )
                )
            else:
                lines.append(
                    tr(
                        "Записи хранятся на сервере.",
                        "Records are stored on the server.",
                    )
                )
        if info.get("failed") or info.get("uncertain"):
            rows.append(
                [
                    (
                        tr("⚠️ Проверить доставку", "⚠️ Check delivery"),
                        "jobs" if info.get("uncertain") else "queue",
                    )
                ]
            )
        if pin.get("enabled"):
            rows.append([(tr("🔒 Заблокировать", "🔒 Lock now"), "lock")])
        return await show("\n".join(lines), rows, None)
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
            details = await bot.get_chat(chat)
            await rpc(
                uid,
                "source",
                chat=chat,
                on=command == "netsor",
                label=details.title or "",
            )
        return await show(tr("Настройка группы сохранена.", "Group settings saved."))
    if op in ("list", "item", "history", "calendar"):
        return await panels.archive(uid, root, op, args, show)
    if op in ("security", "audit", "rights", "candidates"):
        return await panels.security(uid, root, pin, op, args, show)
    if op == "ask":
        task = args[0]
        if task not in ("erase", "restore") and not root:
            raise PermissionError
        prompt = tr("Подтвердите действие", "Confirm action")
        if task == "retrydelete":
            return await show(
                tr(
                    "Повторить обработку уведомления об удалении? Сообщение попадёт в архив, если оно ещё доступно в буфере и сбор разрешён.",
                    "Retry this deletion notification? Recovery requires an available buffered message and current permission.",
                ),
                [
                    [
                        (
                            tr("Повторить", "Retry"),
                            guard.confirmation(uid, f"retrydelete:{int(args[1])}"),
                        )
                    ]
                ],
                "inbox",
            )
        if task == "enable":
            prompt = tr(
                "Включить архив для всех личных чатов?\n\nЯ подтверждаю, что предупредил собеседников и получил согласие на архивирование. Это относится и к новым диалогам, доступным через Telegram Business.\n\nБот не пишет от моего имени. Только тестовые данные.",
                "Enable all private chats?\n\nI confirm I have notified my contacts and obtained consent for archiving. This includes new chats available through Telegram Business.\n\nThe bot will not message contacts on my behalf. Synthetic data only.",
            )
        elif task == "grant":
            scope = (
                tr("администратор групп", "group administrator")
                if args[2] == "0"
                else tr(
                    "расшифровка всех записей чата ", "decrypt all records in chat "
                )
                + args[2]
            )
            prompt = (
                tr("Выдать доступ", "Grant access")
                if args[3] == "1"
                else tr("Отозвать доступ", "Revoke access")
            )
            prompt += f"\nID {args[1]} · {scope}"
        elif task == "source":
            prompt = (
                tr("Включить сбор", "Resume collection")
                if args[-1] == "1"
                else tr("Остановить сбор", "Pause collection")
            ) + f" · {args[1]}?"
        elif task == "set":
            if args[1] in flags():
                prompt = (
                    flags()[args[1]]
                    + " · "
                    + (
                        tr("включить?", "turn on?")
                        if args[2] == "1"
                        else tr("выключить?", "turn off?")
                    )
                )
                if args[1] == "dialog" and args[2] == "1":
                    prompt += tr(
                        "\nС этого момента сохраняются обе стороны всех включённых диалогов, включая ваши сообщения и правки. Выгрузка доступна только владельцу.",
                        "\nSave both sides of all enabled chats from now on, including your messages and edits. Only the owner can export.",
                    )
                elif args[1] == "dialog":
                    prompt += tr(
                        "\nУже сохранённые диалоги останутся доступны до конца срока хранения.",
                        "\nSaved dialogs remain available until they expire.",
                    )
            elif args[1] == "retention_days":
                prompt = (
                    tr(
                        "Срок хранения, дней. Старые записи будут удалены — ",
                        "Retention in days. Older records will be deleted — ",
                    )
                    + args[2]
                )
            else:
                prompt = tr("Порог Markdown — ", "Markdown threshold — ") + args[2]
        elif task in ("erase", "restore", "retry", "dialog"):
            prompt = (
                {
                    "erase": tr(
                        "Удалить запись и её ключ?", "Delete the record and its key?"
                    ),
                    "dialog": tr(
                        "Отправить обе стороны диалога одним открытым файлом в этот чат?",
                        "Send both sides of this dialog as one decrypted file here?",
                    ),
                    "restore": tr(
                        "Отправить открытые данные в этот личный чат Telegram?",
                        "Send the decrypted content to this private Telegram chat?",
                    ),
                    "retry": tr(
                        "Отправить ещё раз? Возможен дубль.",
                        "Resend? This may create a duplicate.",
                    ),
                }[task]
                + "\n"
                + args[1]
            )
        else:
            raise ValueError
        return await show(
            prompt,
            [[(tr("Подтвердить", "Confirm"), guard.confirmation(uid, ":".join(args)))]],
            back="cfg"
            if task == "set"
            else "sources:0"
            if task == "source"
            else "home",
        )
    if op in ("restore", "dialog"):
        if uid in _restores or len(_restores) >= 2:
            return await show(
                tr(
                    "Уже идёт восстановление. Повторите позже.",
                    "Restoration in progress. Try again later.",
                )
            )
        if op == "dialog":
            await show(
                tr(
                    "Собираю файл. Он придёт сюда отдельным сообщением.",
                    "Preparing your file. It will arrive here as a separate message.",
                ),
                back="dialogs:" + (args[1] if len(args) > 1 else "0"),
            )
        else:
            await show(
                tr(
                    "Запрошено восстановление. Доступ проверяется.",
                    "Restoration requested. Checking permissions.",
                )
            )
        _restores[uid] = asyncio.create_task(
            send_restored(bot, uid, args[0], op == "dialog")
        )
        return
    if op == "erase":
        await rpc(uid, "erase", id=args[0])
        return await show(tr("Запись удалена.", "Record deleted."))
    if not root:
        raise PermissionError
    if op == "dialogs":
        return await panels.dialogs(uid, int(args[0]), await settings(uid), info, show)
    if op == "download":
        chat = int(args[0])
        back = "dialogs:" + args[1]
        records = (await rpc(uid, "overview", dialogs=True, chat=chat))["rows"]
        if not records:
            return await show(
                tr("Диалог больше недоступен.", "Dialog no longer available."),
                back=back,
            )
        row = records[0]
        fmt = (
            tr("ZIP с текстом и вложениями", "ZIP with text and attachments")
            if row["media"]
            else tr("Текстовый файл Markdown", "Markdown text file")
        )
        return await show(
            "💬 "
            + panels.clean(row["label"], chat)
            + "\n"
            + fmt
            + tr(f" · Записей: {row['count']}", f" · Records: {row['count']}")
            + "\n\n"
            + tr(
                "Пришлю расшифрованную переписку сюда, в личный чат с ботом. В группу файл не попадёт.",
                "I’ll send both sides of the conversation here as a decrypted file. It won’t go to the group.",
            ),
            [
                [
                    (
                        tr("📥 Получить файл", "📥 Get file"),
                        guard.confirmation(uid, f"dialog:{chat}:{args[1]}"),
                    )
                ]
            ],
            back,
        )
    if op == "storage":
        graphics = (await settings(uid))["graphics"]
        dest = info.get("destination")
        title = tr("Архивная группа", "Archive group")
        if dest:
            try:
                title += " · " + (await bot.get_chat(dest)).title
            except Exception:
                title += " · " + str(dest)
        else:
            title += tr(" не подключена", " not connected")
        return await show(
            title
            + "\n\n"
            + tr(
                "В группу поступают зашифрованные файлы удалённых входящих. Полные диалоги остаются на сервере.\n\nЧтобы назначить группу, добавьте туда бота и отправьте /destination.",
                "The group receives encrypted files for deleted incoming messages. Full dialogs stay on the server.\n\nTo choose a group, add the bot there and send /destination.",
            ),
            [
                [(tr("Проверить отправки", "Check deliveries"), "jobs")],
                [
                    (
                        flags()["graphics"]
                        + " · "
                        + (tr("вкл", "on") if graphics else tr("выкл", "off")),
                        f"ask:set:graphics:{int(not graphics)}",
                    )
                ],
            ],
            "cfg",
        )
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
    if op == "grant":
        await rpc(
            uid, "grant", target=int(args[0]), chat=int(args[1]), on=args[2] == "1"
        )
        return await show(tr("Права обновлены.", "Permissions updated."))
    if op == "source":
        await rpc(uid, "source", chat=int(args[0]), on=args[1] == "1")
        op = "sources"
        args = ["0"]
    if op == "excluded":
        return await show(
            tr(
                "Сбор исключён из-за таймера или отказа участника.",
                "Collection is excluded by a timer or opt-out.",
            ),
            back="sources:0",
        )
    if op in ("sources", "pick", "assign"):
        return await panels.sources(uid, op, args, show)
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
    if op in ("days", "threshold") and not args:
        field, values = (
            ("retention_days", [7, 30, 90, 365])
            if op == "days"
            else ("markdown_threshold", [500, 1000, 2000, 4000])
        )
        return await show(
            tr("Сколько дней хранить записи?", "How many days should records be kept?")
            if op == "days"
            else tr(
                "С какой длины текста присылать файл вместо сообщения? Выберите число символов.",
                "How many characters should trigger delivery as a file?",
            ),
            [[(str(v), f"ask:set:{field}:{v}") for v in values]],
            "cfg",
        )
    if op in ("cfg", "set"):
        cfg = await settings(uid, (args[0], int(args[1])) if op == "set" else None)
        if op == "set" and args[0] == "dialog":
            return await panels.dialogs(uid, 0, cfg, info, show)
        rows = [
            [
                (
                    label + " · " + (tr("вкл", "on") if cfg[k] else tr("выкл", "off")),
                    f"ask:set:{k}:{int(not cfg[k])}",
                )
            ]
            for k, label in flags().items()
            if k != "graphics"
        ]
        rows.extend(
            [
                [(tr("Какие чаты сохранять", "Choose chats"), "sources:0")],
                [(tr("Архивная группа", "Archive group"), "storage")],
                [
                    (
                        tr(
                            f"Хранить {cfg['retention_days']} дн.",
                            f"Keep {cfg['retention_days']} days",
                        ),
                        "days",
                    ),
                    (f"Markdown · {cfg['markdown_threshold']}", "threshold"),
                ],
                [
                    (tr("Язык", "Language"), "lang"),
                    (tr("Сервер", "Server"), "server"),
                    (tr("О боте", "About"), "about"),
                ],
            ]
        )
        return await show(tr("⚙️ Настройки", "⚙️ Settings"), rows)
    raise ValueError


def command(text):
    cmd, *args = (text or "").split() or [""]
    if cmd == "/inbox":
        return "inbox"
    if cmd == "/dialogs":
        return "dialogs:0"
    if cmd in commands.SHORTCUTS:
        return commands.SHORTCUTS[cmd]
    if cmd == "/history":
        return commands.history(args)
    if cmd == "/lock":
        return "lock"
    if cmd == "/security":
        return "security"
    if cmd.removeprefix("/") in health.PAGES and cmd.startswith("/"):
        return cmd[1:]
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
