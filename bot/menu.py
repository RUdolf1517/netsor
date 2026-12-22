import asyncio
import re
from datetime import UTC, datetime

from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup

from . import commands, guard, health, panels
from .i18n import select, tr
from .ipc import rpc, settings
from .maintenance import panel
from .records import export_dialog, restore

_restores = {}
_searches = {}


def search_query(uid, token):
    current = _searches.get(uid)
    if not current or current[0] != token:
        raise PermissionError
    return current[1]


def forget_search(uid, token):
    if _searches.get(uid, (None,))[0] == token:
        _searches.pop(uid, None)


async def send_restored(bot, uid, key, dialog=False, options=()):
    try:
        if dialog:
            return await export_dialog(bot, uid, int(key), *options)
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
            [
                Button(text=t, url=v)
                if v.startswith("https://")
                else Button(text=t, callback_data=v)
                for t, v in row
            ]
            for row in rows
        ]
    )


def date(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%d.%m.%Y %H:%M UTC")


def navigation():
    return [
        [
            (tr("📖 Как пользоваться", "📖 How to use"), "help"),
            (tr("🔒 Приватность", "🔒 Privacy"), "privacy"),
        ],
        LANG,
    ]


def home():
    return [
        [
            (tr("💬 Полные диалоги", "💬 Full dialogs"), "dialogs:0"),
            (tr("📦 Архив", "📦 Archive"), "list:0:"),
        ],
        [
            (tr("⚙️ Настройки", "⚙️ Settings"), "cfg"),
            (tr("🔐 Безопасность", "🔐 Security"), "security"),
        ],
        *navigation(),
    ]


def flags():
    return {
        "search": tr("🔎 Поиск по тексту", "🔎 Text search"),
        "opt_in": tr("Новые чаты вручную", "Approve new chats"),
        "graphics": tr("♟ Шахматная графика", "♟ Chess diagrams"),
        "edits": tr("✏️ Изменения", "✏️ Edits"),
        "deletions": tr("🗑 Удаления", "🗑 Deletions"),
        "dialog": tr("📚 Полные диалоги", "📚 Full dialogs"),
        "media": tr("📎 Медиа", "📎 Media"),
    }


def notice():
    return tr(
        "NETSOR сохраняет разрешённые сообщения, включая версии до изменения и удаления, и доступные вложения на VPS. Владелец и назначенные им пользователи могут читать архив. В группу поступают зашифрованные файлы. Только тестовые данные. Отзыв согласия — /stop. Удаление своих записей — в личном меню «Архив».",
        "NETSOR saves messages you agree to archive, including earlier versions and available attachments, on a private server. The owner and authorized users can read them. The archive group receives encrypted files. Use synthetic data only. Send /stop to withdraw consent. Delete your own records in Archive in a private chat with the bot.",
    )


LANG = [("🇷🇺 Русский", "lang:ru"), ("🇬🇧 English", "lang:en")]


HOME = home()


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
    guard.take_prompt(uid)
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
                "Сбор для вашего диалога остановлен. Ранее сохранённые сообщения можно удалить отдельно.",
                "Collection for your chat has stopped. You can erase your earlier messages separately.",
            ),
            [[(tr("Удалить мои сообщения", "Erase my messages"), "ask:erase_mine")]],
            "privacy",
        )
    if op == "privacy":
        return await show(
            tr(
                "🔒 Политика конфиденциальности NETSOR\n\n"
                "1. В подключённых чатах Telegram Business бот получает сообщения, вложения, имена и ID. За обработку данных, уведомление и согласие отвечает администратор этой установки. Бот не запрашивает подтверждение у каждого собеседника.\n\n"
                "2. Входящие по умолчанию остаются в зашифрованном буфере до 24 часов после получения или правки. Изменения и удаления могут попасть в архив. Полные диалоги включают обе стороны.\n\n"
                "3. Срок архива задаёт владелец, по умолчанию 30 дней. Владелец и читатели с доступом к чату могут расшифровать записи. Выгрузки проходят через Telegram.\n\n"
                "4. Кнопка отказа или /stop останавливает новый сбор для вашего чата. Удаление своих сообщений требует отдельного подтверждения. Резервные копии и выгрузки могут сохраниться.\n\n"
                "5. Бот не передаёт разработчику архив, ключи или телеметрию. Встроенного доступа к вашему архиву у разработчика нет.\n\n"
                "По вопросам конфиденциальности пишите на rudolfzinovev@protonmail.com. Запросы по конкретному архиву выполняет администратор установки.",
                "🔒 NETSOR privacy policy\n\n"
                "1. In connected Telegram Business chats the bot receives messages, attachments, names and IDs. The installation administrator is responsible for data processing, notice and consent. The bot does not ask each contact for confirmation.\n\n"
                "2. Incoming messages are buffered encrypted for up to 24 hours after receipt or an edit by default. Edits and deletions may be archived. Full dialogs include both sides.\n\n"
                "3. The owner sets retention, initially 30 days. The owner and authorized chat readers can decrypt records. Exports pass through Telegram.\n\n"
                "4. Tap Stop collection or send /stop to stop new collection for your chat. Erasing your messages requires separate confirmation. Backups and exports may remain.\n\n"
                "5. The bot sends no archive, keys or telemetry to the developer. The developer has no built-in access to your archive.\n\n"
                "For privacy questions email rudolfzinovev@protonmail.com. The installation administrator handles requests about a specific archive.",
            ),
            [
                [
                    (
                        tr("📄 Полный документ", "📄 Full policy"),
                        "https://github.com/RUdolf1517/netsor/blob/main/PRIVACY.md",
                    )
                ],
                [(tr("⏸ Остановить сбор", "⏸ Stop collection"), "stop")],
                [(tr("Удалить мои сообщения", "Erase my messages"), "ask:erase_mine")],
            ],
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
            [
                [(tr("Открыть по PIN", "Unlock with PIN"), "pin:unlock")],
                [(tr("🔒 Приватность", "🔒 Privacy"), "privacy")],
                LANG,
            ],
            None,
        )
    if pin.get("enabled"):
        await rpc(uid, "interactive")
    if op == "help":
        return await show(
            tr("📖 NETSOR · как пользоваться", "📖 NETSOR · how to use")
            + "\n\n"
            + commands.help_text(),
            [
                [
                    (tr("📦 Об архиве", "📦 Using the archive"), "guide:archive"),
                    (tr("🔎 О поиске", "🔎 Finding records"), "guide:search"),
                ],
                [
                    (tr("🔐 Доступ", "🔐 Access"), "guide:access"),
                    (tr("🔒 Приватность", "🔒 Privacy"), "privacy"),
                ],
            ],
        )
    if op == "guide":
        sections = {
            "archive": tr(
                "📦 Архив\n\nВыберите дату в UTC или тип записи. В карточке доступны история версий и удаление своих записей. Удаление в Telegram может оставить копию в архиве.",
                "📦 Archive\n\nChoose a UTC date or record type. Open a record to see versions or erase your own entry. Deleting a message in Telegram may leave an archived copy.",
            ),
            "search": tr(
                "🔎 Поиск\n\nНажмите «Поиск» и отправьте слово. Для поиска по личным меткам откройте доступную для чтения запись и добавьте метку. Звезда сохраняет запись в избранном.",
                "🔎 Search\n\nTap Search and send a word. Tag a readable record to find it by your private label. Tap the star to add it to Favorites.",
            ),
            "access": tr(
                "🔐 Доступ\n\nВладелец выдаёт доступ к чтению по ID для каждого чата отдельно. ID указан на главном экране. Если доступен PIN, включите его в разделе «Безопасность».",
                "🔐 Access\n\nThe owner grants read access per chat using your ID on the home screen. If eligible, set a PIN in Security.",
            ),
        }
        return await show(
            sections[args[0]], [[(tr("📦 Архив", "📦 Archive"), "list:0:")]], "help"
        )
    if op == "my_id":
        return await show(tr("Ваш Telegram ID", "Your Telegram ID") + f" · {uid}")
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
    if op in ("server", "update", "check_status", "prepare", "apply"):
        return await panel(uid, owner, op, args, show)
    if op == "confirm":
        op, *args = guard.consume(uid, args[0]).split(":")
    elif op in (
        "group",
        "retrydelete",
        "erase_mine",
        "chat_days",
        "dialog",
        "restore",
        "erase",
        "grant",
        "source",
        "retry",
        "retry_render",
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
        if data.get("blocked"):
            lines.append(tr(
                "⚠️ Нечитаемое событие. Проверьте базу и версию бота",
                "⚠️ Unreadable event. Check database and bot version",
            ) + f" · #{data['blocked']}")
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
            rows.extend(navigation())
            return await show(
                tr(
                    f"♞ NETSOR · личный архив\n\n👤 Telegram ID · {uid}\n"
                    "• Владелец выдаёт доступ к чтению по вашему ID.\n"
                    "• Отказ от сбора и удаление сообщений — в разделе «Приватность».",
                    f"♞ NETSOR · personal archive\n\n👤 Telegram ID · {uid}\n"
                    "• The owner grants read access using your ID.\n"
                    "• Open Privacy to stop collection or erase your messages.",
                ),
                rows,
                None,
            )
        cfg = await settings(uid)
        rows = home()
        lines = [tr("♞ NETSOR · управление", "♞ NETSOR · dashboard"), f"👤 Telegram ID · {uid}", ""]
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
                tr("📦 Записей в архиве", "📦 Archive records")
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
            if info["destination"]:
                lines.append(
                    tr(
                        "В группу отправляю только зашифрованные записи.",
                        "Only encrypted records go to the group.",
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
    if op == "erase_mine":
        count = (await rpc(uid, "erase_mine"))["removed"]
        return await show(tr(f"Удалено записей: {count}", f"Records erased: {count}"))
    if op == "chat_days" and root:
        await rpc(uid, "chat_days", chat=int(args[0]), days=int(args[1]))
        return await show(
            tr("Срок хранения изменён.", "Retention updated."), back="sources:0"
        )
    if op == "retention" and root:
        chat = int(args[0])
        return await show(
            tr(
                "Сколько дней хранить этот диалог?",
                "How many days should this chat be kept?",
            ),
            [
                [(str(d), f"ask:chat_days:{chat}:{d}") for d in (1, 7, 30, 90)],
                [(tr("Общий срок", "Use default"), f"ask:chat_days:{chat}:0")],
            ],
            "sources:0",
        )
    if op in ("favorite", "tag"):
        if op == "tag":
            await rpc(uid, "mark", id=args[0], tag=":".join(args[1:]))
        else:
            await rpc(uid, "mark", id=args[0], favorite=args[1] == "1")
        return await panels.archive(uid, root, "item", args, show)
    if op == "lookup":
        guard.prompt(uid, "lookup")
        return await show(
            tr(
                "Отправьте ID записи (24 символа) или числовой ID чата в течение двух минут.",
                "Send a record ID (24 characters) or numeric chat ID within two minutes.",
            ),
            back="list:0:",
        )
    if op == "invalid_id":
        return await show(
            tr("Проверьте ID записи или чата.", "Check the record or chat ID."),
            back="lookup",
        )
    if op in ("searchhelp", "label"):
        if op == "label":
            guard.prompt(uid, "tag:" + args[0])
            return await show(
                tr(
                    "🏷 Личная метка\n\nОтправьте метку в течение двух минут. Для удаления отправьте один минус (−).",
                    "🏷 Private tag\n\nSend a tag within two minutes. Send a single minus (−) to remove it.",
                ),
                back="item:" + args[0],
            )
        guard.prompt(uid, "search")
        return await show(
            tr(
                "🔎 Поиск по архиву\n\nОтправьте слово или метку в течение двух минут. Поиск по тексту и именам файлов доступен для записей, сохранённых с включённым индексом.",
                "🔎 Search archive\n\nSend a word or tag within two minutes. Text and filename search covers records saved with indexing enabled.",
            ),
            back="list:0:",
        )
    if op == "too_long":
        return await show(tr("Текст слишком длинный. Откройте ввод ещё раз.", "Text too long. Open the prompt again."))
    if op in ("search", "moresearch"):
        query = ":".join(args) if op == "search" else search_query(uid, args[0])
        result = await rpc(
            uid,
            "search",
            query=query,
            before=int(args[1]) if op == "moresearch" else 2**63 - 1,
        )
        rows = []
        for key in result["rows"]:
            found = (await rpc(uid, "list", id=key))["rows"]
            if found:
                record = found[0]
                title = await panels.name(uid, record[1]) if root else str(record[1])
                rows.append([(title + " · " + date(record[2]), "item:" + key)])
        if result["before"]:
            # Store a short-lived query separately from privileged confirmations.
            import secrets

            token = secrets.token_hex(8)
            _searches[uid] = (token, query)
            asyncio.get_running_loop().call_later(120, forget_search, uid, token)
            rows.append(
                [(tr("Далее", "Next"), f"moresearch:{token}:{result['before']}")]
            )
        return await show(
            tr("Результаты поиска", "Search results")
            if rows
            else tr("Ничего не найдено.", "No results."),
            rows,
            "list:0:",
        )
    if op in ("list", "item", "history", "calendar"):
        return await panels.archive(uid, root, op, args, show)
    if op in ("security", "audit", "rights", "candidates"):
        return await panels.security(uid, root, pin, op, args, show)
    if op == "ask":
        task = args[0]
        if task not in ("erase", "restore", "erase_mine") and not root:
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
        if task == "erase_mine":
            prompt = tr(
                "Удалить все ваши сообщения из активного архива и буфера? Метки и избранное тоже будут удалены. Настройка сбора не изменится. Копии могут остаться в резервных снимках и выгрузках.",
                "Erase all messages you authored from the active archive and buffer? Your tags and favorites will also be removed. Collection settings stay unchanged. Backups and exports may retain copies.",
            )
        elif task == "chat_days":
            prompt = tr(
                "Сменить срок хранения? Более старые записи будут удалены.",
                "Change retention? Older records will be erased.",
            )
        elif task == "enable":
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
            if len(args) > 4:
                prompt += tr(f" · на {args[4]} ч.", f" · {args[4]} hours")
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
                if args[1] == "search":
                    prompt += tr(
                        "\nНовые тексты и имена файлов будут индексироваться локально в зашифрованном виде. Отключение удалит индекс.",
                        "\nNew text and filenames are indexed locally under encryption. Disabling clears the index.",
                    )
                if args[1] == "opt_in":
                    prompt += tr(
                        "\nПри включении новые чаты остаются на паузе, пока вы не разрешите запись. Текущие чаты не изменятся.",
                        "\nWhen enabled, new chats start paused until you approve recording. Existing chats are unaffected.",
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
        elif task in ("erase", "restore", "retry", "retry_render", "dialog"):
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
                    "retry_render": tr(
                        "Повторить сборку PGN?", "Retry PGN generation?"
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
    if op == "collection" and root:
        kind, key = args
        if kind not in ("album", "timeline"):
            raise ValueError
        records = (await rpc(uid, "list", id=key))["rows"]
        if not records:
            raise PermissionError
        chat = records[0][1]
        return await show(
            tr(
                "Отправить доступные удалённые части альбома сюда в ZIP? Telegram может передать не все элементы.",
                "Send the available deleted album items here as a ZIP? Some items may be missing.",
            )
            if kind == "album"
            else tr(
                "Отправить сохранённые версии и изменения сюда открытым файлом?",
                "Send the stored versions and changes here as a decrypted file?",
            ),
            [
                [
                    (
                        tr("Получить", "Get file"),
                        guard.confirmation(uid, f"dialog:{chat}:0:{kind}:{key}"),
                    )
                ]
            ],
            back="item:" + key,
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
            send_restored(
                bot,
                uid,
                args[0],
                op == "dialog",
                (args[2], int(args[3]), int(args[4]))
                if op == "dialog" and len(args) == 5
                else ("md", 0, 2**63 - 1, args[2], args[3])
                if op == "dialog" and len(args) == 4
                else (),
            )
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
        if len(args) == 5:
            fmt = args[2]
            if fmt not in ("md", "json", "html"):
                raise ValueError
            start, end = int(args[3]), int(args[4])
            if start >= end:
                raise ValueError
            return await show(
                tr(
                    "Получить расшифрованный файл здесь?",
                    "Receive a decrypted file here?",
                )
                + "\n"
                + panels.clean(row["label"], chat)
                + " · "
                + fmt.upper()
                + "\n"
                + date(start)
                + " – "
                + date(end - 1),
                [
                    [
                        (
                            tr("Получить файл", "Get file"),
                            guard.confirmation(
                                uid, f"dialog:{chat}:0:{fmt}:{start}:{end}"
                            ),
                        )
                    ]
                ],
                back,
            )
        cfg = await settings(uid)
        days = row.get("days") or cfg["retention_days"]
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
            + tr(
                f" · {days} дн.",
                f" · {days} days",
            )
            + "\n\n" + panels.dialog_stats(row, cfg, info)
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
                ],
                [(tr("Формат и даты", "Format and dates"), f"formats:{chat}")],
            ],
            back,
        )
    if op == "formats":
        chat = int(args[0])
        return await show(
            tr(
                "Укажите формат и даты включительно по UTC. Вместо html можно выбрать json или md.",
                "Choose format and inclusive UTC dates. Use json or md instead of html if preferred.",
            )
            + f"\n/export {chat} html 2026-01-01 2026-12-31",
            back=f"download:{chat}:0",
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
                "В группу поступают зашифрованные файлы удалённых и изменённых входящих. Полные диалоги остаются на сервере.\n\nЧтобы назначить группу, добавьте туда бота и отправьте /destination.",
                "The group receives encrypted files for deleted and edited incoming messages. Full dialogs stay on the server.\n\nTo choose a group, add the bot there and send /destination.",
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
            uid,
            "grant",
            target=int(args[0]),
            chat=int(args[1]),
            on=args[2] == "1",
            hours=int(args[3]) if len(args) > 3 else 0,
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
    if op in ("retry", "retry_render"):
        await rpc(uid, op, id=args[0])
        return await show(tr("Передано в очередь.", "Queued."))
    if op == "jobs":
        jobs = await rpc(uid, "uncertain")
        return await show(
            tr(
                "Сначала проверьте наличие файла в группе.",
                "Check the archive group for the file before retrying.",
            ),
            [
                [(key, "ask:retry:" + key)]
                for key in jobs["ids"]
            ] + [
                [("⚠ PGN · " + key, "ask:retry_render:" + key)]
                for key in jobs.get("render", [])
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
    if cmd == "/export" and len(args) == 4:
        start, end = [
            int(datetime.strptime(v, "%Y-%m-%d").replace(tzinfo=UTC).timestamp())
            for v in args[2:]
        ]
        if args[1] not in ("html", "json", "md"):
            raise ValueError
        return f"download:{int(args[0])}:0:{args[1]}:{start}:{end + 86400}"
    if cmd == "/search":
        return "search:" + " ".join(args) if args else "searchhelp"
    if cmd == "/tag" and args:
        return "tag:" + args[0] + ":" + " ".join(args[1:])
    if cmd == "/erase_mine":
        return "ask:erase_mine"
    if cmd == "/grant" and len(args) == 3:
        if not 1 <= int(args[2]) <= 8760 or int(args[1]) == 0:
            raise ValueError
        return f"ask:grant:{int(args[0])}:{int(args[1])}:1:{int(args[2])}"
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
    if cmd == "/update":
        return "update"
    if cmd in ("/server", "/status"):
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


def private_action(uid, owner, text):
    pending = guard.take_prompt(uid)
    text = (text or "").strip()
    if pending and text and not text.startswith("/"):
        if len(text.encode()) > (512 if pending == "search" else 256):
            return "too_long"
        if pending == "lookup":
            if re.fullmatch("[0-9a-fA-F]{24}", text):
                return "item:" + text.lower()
            if re.fullmatch("-?[0-9]{1,18}", text):
                return f"list:0:chat={int(text)}"
            return "invalid_id"
        if pending.startswith("tag:") and text in ("-", "−"):
            text = ""
        return pending + ":" + text
    raw, *args = text.split() or [""]
    name = raw.partition("@")[0]
    if uid != owner and name not in commands.PUBLIC and name != "/stop":
        return "home"
    return command(" ".join([name, *args]))
