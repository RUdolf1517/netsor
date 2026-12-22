"""Bilingual archive, permission and privacy views."""

from calendar import Calendar
from datetime import UTC, datetime, timedelta

from .i18n import tr
from .ipc import rpc


def page(rows, offset, size, more, link):
    nav = []
    if offset:
        nav.append((tr("← Ранее", "← Previous"), link(max(offset - size, 0))))
    if more:
        nav.append((tr("Далее →", "Next →"), link(offset + size)))
    if nav:
        rows.append(nav)


def clean(label, chat):
    return " ".join((label or str(chat)).split())[:32]


async def name(uid, chat):
    label = (await rpc(uid, "label", chat=chat)).get("label")
    return clean(label, chat)


def calendar(month):
    first = datetime.strptime(month, "%Y-%m").date()
    prev = (first - timedelta(days=1)).strftime("%Y-%m")
    nxt = (first + timedelta(days=32)).strftime("%Y-%m")
    rows = [
        [("‹", "calendar:" + prev), (month, "calendar:today"), ("›", "calendar:" + nxt)]
    ]
    days = tr("Пн Вт Ср Чт Пт Сб Вс", "Mo Tu We Th Fr Sa Su").split()
    rows.append([(d, "noop") for d in days])
    for week in Calendar().monthdayscalendar(first.year, first.month):
        rows.append(
            [
                (str(day), f"list:0:date={month}-{day:02d}") if day else ("·", "noop")
                for day in week
            ]
        )
    return rows


async def archive(uid, root, op, args, show):
    if op == "calendar":
        month = datetime.now(UTC).strftime("%Y-%m") if args[0] == "today" else args[0]
        return await show(
            tr("📅 Выберите дату · UTC", "📅 Choose a date · UTC"),
            calendar(month),
            "list:0:",
        )
    if op == "item":
        key = args[0]
        entries = (await rpc(uid, "list", id=key))["rows"]
        if not entries:
            return await show(tr("Запись недоступна.", "Record unavailable."))
        _, chat, ts, event, ready, mine, media, reader, mid, version = entries[0]
        source = await name(uid, chat) if root else str(chat)
        kind = {
            "deleted": tr("🗑 Удалено", "🗑 Deleted"),
            "edited": tr("✏️ Изменено", "✏️ Edited"),
        }.get(event, tr("📥 Получено", "📥 Received"))
        state = (
            tr("🔐 Зашифровано", "🔐 Encrypted")
            if ready
            else tr("⏳ В очереди", "⏳ Queued")
        )
        stamp = datetime.fromtimestamp(ts, UTC).strftime("%d %b %Y · %H:%M UTC")
        text = (
            f"{kind}   /   {'📎' if media else '💬'} {source}\n{stamp}\n\n"
            + tr(
                f"Сообщение {mid} · версия {version}",
                f"Message {mid} · version {version}",
            )
            + f"\n{state}\nID  {key}"
        )
        rows = []
        if reader:
            marks = await rpc(uid, "mark", id=key)
            if marks.get("missing_edit"):
                text += "\n" + tr(
                    "Это предыдущая версия. Правка недоступна.",
                    "Previous version. The edit is unavailable.",
                )
            if root and marks.get("album"):
                rows.append(
                    [
                        (
                            tr("📷 Получить альбом", "📷 Get album"),
                            f"collection:album:{key}",
                        )
                    ]
                )
            if root and version > 1:
                rows.append(
                    [
                        (
                            tr("Сравнить версии", "Compare versions"),
                            f"collection:timeline:{key}",
                        )
                    ]
                )
            if marks["tag"]:
                text += "\n🏷 " + marks["tag"]
            rows.append(
                [
                    (
                        tr("Убрать из избранного", "Unfavorite")
                        if marks["favorite"]
                        else tr("⭐ В избранное", "⭐ Favorite"),
                        f"favorite:{key}:{int(not marks['favorite'])}",
                    )
                ]
            )
            rows[-1].append((tr("🏷 Метка", "🏷 Tag"), "label:" + key))
        if ready and reader:
            rows.append([(tr("🔓 Восстановить", "🔓 Restore"), "ask:restore:" + key)])
        rows.append(
            [(tr("🕘 История версий", "🕘 Version history"), "history:0:" + key)]
        )
        if mine or root:
            rows.append([(tr("Удалить запись", "Delete record"), "ask:erase:" + key)])
        return await show(text, rows, "list:0:")
    offset = int(args[0])
    event = args[1]
    history = op == "history"
    rows = []
    query = {}
    if history:
        query["id"] = event
        title = tr("🕘 История версий", "🕘 Version history")
    else:
        rows = [
            [
                (tr("🗑 Удалённые", "🗑 Deleted"), "list:0:deleted"),
                (tr("✏️ Изменённые", "✏️ Edited"), "list:0:edited"),
            ],
            [
                (tr("📎 Медиа", "📎 Media"), "list:0:media"),
                (tr("📅 Дата", "📅 Date"), "calendar:today"),
            ],
        ]
        rows.append(
            [
                (tr("⭐ Избранное", "⭐ Favorites"), "list:0:favorite"),
                (tr("🔎 Поиск", "🔎 Search"), "searchhelp"),
            ]
        )
        if root:
            rows.append([(tr("👤 По диалогу", "👤 By chat"), "pick:0")])
        rows.append([(tr("По ID записи или чата", "By record or chat ID"), "lookup")])
        if event.startswith("chat="):
            query["chat"] = int(event[5:])
        elif event.startswith("date="):
            query["date"] = event[5:]
        elif event == "favorite":
            query["favorite"] = True
        elif event == "media":
            query["media"] = True
        else:
            query["event"] = event
        title = tr("📦 Архив", "📦 Archive")
        if event:
            title += " · " + {
                "deleted": tr("удалённые", "deleted"),
                "edited": tr("изменённые", "edited"),
                "media": tr("медиа", "media"),
                "favorite": tr("избранное", "favorites"),
            }.get(event, event.split("=")[-1])
            rows.append([(tr("Все записи", "All records"), "list:0:")])
    entries = (await rpc(uid, op, offset=offset, **query))["rows"]
    for key, chat, ts, kind, ready, _, media, _, mid, version in entries[:5]:
        stamp = datetime.fromtimestamp(ts, UTC).strftime("%d.%m %H:%M")
        icon = (
            "⏳"
            if not ready
            else {"deleted": "🗑", "edited": "✏️"}.get(kind, "📎" if media else "💬")
        )
        source = await name(uid, chat) if root else str(chat)
        rows.append([(f"{icon} {source} · {stamp}", "item:" + key)])
    page(rows, offset, 5, len(entries) > 5, lambda i: f"{op}:{i}:{event}")
    if not entries:
        title += "\n\n" + tr("Здесь пока нет записей.", "No records here yet.")

    return await show(title, rows, "item:" + event if history else "home")


def coverage(row):
    if row.get("missing_files") or row.get("missing_edits"):
        return "🟠", tr("Есть пропуски", "Known gaps")
    if row.get("unknown", 1):
        return "⚪", tr("Неполные данные о вложениях", "Attachment history incomplete")
    return "🟢", tr("Известных пропусков нет", "No known gaps")


def dialog_stats(row, cfg, info):
    icon, status = coverage(row)
    if "messages" not in row:
        return tr("Статистика недоступна", "Statistics unavailable")
    count, incoming = row["messages"], row["incoming"]
    first, last = [
        datetime.fromtimestamp(row[key], UTC).strftime("%d.%m.%Y %H:%M")
        for key in ("first", "last")
    ]
    lines = [f"{icon} {status}"]
    if row["paused"] or not (
        cfg["dialog"] and info.get("enabled") and info.get("connected")
    ):
        lines.append(tr("⏸ Запись приостановлена", "⏸ Recording paused"))
    lines += [
        tr("Без файла", "Missing attachments") + f" · {row['missing_files']}",
        tr("Недоступные правки", "Missing edits") + f" · {row['missing_edits']}",
    ]
    if row["unknown"]:
        lines.append(
            tr("Версии без проверки вложений", "Versions without attachment checks")
            + f" · {row['unknown']}"
        )
    lines += [
        tr(
            "Учтены только полученные и сохранённые версии.",
            "Only received and retained versions are counted.",
        ),
        "",
        tr("📊 Сообщения", "📊 Messages") + f" · {count}",
        tr(
            f"↓ Входящие {incoming} · ↑ Исходящие {count - incoming}",
            f"↓ Incoming {incoming} · ↑ Outgoing {count - incoming}",
        ),
        tr("Отмечено удалёнными", "Marked deleted") + f" · {row['deleted']}",
        tr("Всего версий", "Total versions") + f" · {row['count']}",
        tr("Вложения во всех версиях", "Attachments across versions")
        + f" · {row['media']}",
    ]
    if row["measured"]:
        size = row["bytes"]
        volume = (
            f"{size / 1048576:.2f} MiB" if size >= 1048576 else f"{size / 1024:.1f} KiB"
        )
        lines.append(
            tr("Объём до шифрования", "Size before encryption")
            + f" · {volume} ({row['measured']}/{row['count']})"
        )
    else:
        lines.append(tr("Объём неизвестен", "Size unknown"))
    lines.append(tr("Получено", "Received") + f" · {first} – {last} UTC")
    return "\n".join(lines)


async def dialogs(uid, offset, cfg, info, show):
    saved = (await rpc(uid, "overview", dialogs=True, offset=offset))["rows"]
    enabled = cfg["dialog"]
    days = cfg["retention_days"]
    lines = [tr("💬 Полные диалоги", "💬 Full dialogs")]
    if not enabled:
        lines.append(
            tr(
                "Новые сообщения не сохраняются в диалоги.",
                "New messages are not being added to dialogs.",
            )
        )
    elif not info.get("connected") or not info.get("enabled"):
        lines.append(
            tr(
                "Сбор приостановлен. Завершите настройку на главном экране.",
                "Recording paused. Finish setup on the home screen.",
            )
        )
    else:
        lines.append(
            tr(
                "Сохраняются обе стороны переписки.",
                "Both sides of the conversation are saved.",
            )
        )
    lines += [
        tr(f"Хранение на сервере · {days} дн.", f"Server retention · {days} days"),
        "",
    ]
    rows = []
    if saved:
        lines.append(
            tr(
                "Выберите диалог для статистики и выгрузки.\n🟢 Нет известных пропусков · 🟠 Есть пропуски · ⚪ Не все версии проверены",
                "Select a dialog for statistics and export.\n🟢 No known gaps · 🟠 Known gaps · ⚪ Incomplete checks",
            )
        )
    elif offset:
        lines.append(
            tr("На этой странице больше нет диалогов.", "No more dialogs on this page.")
        )
    else:
        lines.append(
            tr(
                "Здесь появятся новые сообщения после включения. Старую переписку Telegram не передаёт.",
                "New messages will appear here after you turn this on. Telegram does not provide earlier history.",
            )
        )
    for item in saved[:6]:
        chat = item["chat"]
        stamp = datetime.fromtimestamp(item["last"], UTC).strftime("%d.%m")
        rows.append(
            [
                (
                    f"{coverage(item)[0]} {clean(item['label'], chat)} · {item.get('messages', item['count'])} · {stamp}",
                    f"download:{chat}:{offset}",
                )
            ]
        )
    page(rows, offset, 6, len(saved) > 6, lambda i: f"dialogs:{i}")
    if not enabled:
        rows.append(
            [(tr("Включить полные диалоги", "Enable full dialogs"), "ask:set:dialog:1")]
        )
    else:
        rows.append([(tr("⚙️ Настройки записи", "⚙️ Recording settings"), "cfg")])
    return await show("\n".join(lines), rows)


async def sources(uid, op, args, show):
    offset = int(args[0])
    target = int(args[1]) if op == "assign" else None
    data = (await rpc(uid, "sources", offset=offset))["rows"]
    rows = []
    if target:
        rows.append(
            [
                (
                    tr("Администратор групп", "Group administrator"),
                    f"ask:grant:{target}:0:1",
                )
            ]
        )
    for chat, active, _, timed, label, withdrawn, days in data[:6]:
        icon = "🕒" if timed else "⛔" if withdrawn else "🟢" if active else "⚪"
        link = (
            f"list:0:chat={chat}"
            if op == "pick"
            else f"ask:grant:{target}:{chat}:1"
            if target
            else f"ask:source:{chat}:{int(not active)}"
        )
        if op == "sources" and (timed or withdrawn):
            link = "excluded"
        rows.append(
            [
                (
                    f"{icon} {clean(label, chat)}" if label else f"{icon} {chat}",
                    link,
                ),
                *(
                    [(f"📅 {days or tr('Общий', 'Default')}", f"retention:{chat}")]
                    if op == "sources" and chat > 0
                    else []
                ),
            ]
        )
    page(
        rows,
        offset,
        6,
        len(data) > 6,
        lambda i: f"{op}:{i}" + (f":{target}" if target else ""),
    )
    if target:
        return await show(
            tr(f"Выберите доступ для {target}", f"Choose access for {target}"),
            rows,
            "rights:0",
        )
    if op == "pick":
        return await show(tr("👤 Выберите диалог", "👤 Select chat"), rows, "list:0:")
    return await show(
        tr(
            "👤 Диалоги\n\nНовые чаты появятся после сообщения. Нажмите на чат, чтобы изменить сбор.\n\n🟢 Включён   ⚪ Пауза   🕒 Таймер   ⛔ Отказ",
            "👤 Chats\n\nNew chats appear after a message. Tap to change collection.\n\n🟢 On   ⚪ Paused   🕒 Timer   ⛔ Opted out",
        ),
        rows,
        "cfg",
    )


async def security(uid, root, pin, op, args, show):
    if op == "security":
        rows = []
        if pin["enabled"]:
            rows.append(
                [
                    (tr("🔒 Заблокировать", "🔒 Lock now"), "lock"),
                    (tr("Отключить PIN", "Disable PIN"), "pin:remove"),
                ]
            )
        else:
            rows.append([(tr("🔢 Создать PIN", "🔢 Set PIN"), "pin:set")])
        if root:
            rows.extend(
                [
                    [(tr("👥 Доступ", "👥 Permissions"), "rights:0")],
                    [(tr("📋 Журнал", "📋 Activity log"), "audit:0")],
                ]
            )
        rows.append(
            [(tr("Удалить мои сообщения", "Erase my messages"), "ask:erase_mine")]
        )
        state = tr("включён", "on") if pin["enabled"] else tr("выключен", "off")
        return await show(
            tr(
                f"🔐 Безопасность\n\nPIN · {state}\nАвтоблокировка после 5 минут бездействия при включённом PIN.\nДо 5 запросов расшифровки в минуту.",
                "🔐 Security\n\nPIN · "
                + state
                + "\nWith PIN enabled, access locks after 5 minutes of inactivity.\nUp to 5 restore requests per minute.",
            ),
            rows,
        )
    if not root:
        raise PermissionError
    offset = int(args[0])
    data = (await rpc(uid, op, offset=offset))["rows"]
    rows = []
    if op == "audit":
        titles = {
            "restore_ready": ("Расшифровано", "Decrypted"),
            "restore_failed": (
                "Ошибка доступа или расшифровки",
                "Access or decode failed",
            ),
            "erase_mine": ("Массовое удаление", "Bulk erasure"),
            "restore": ("Расшифровка", "Restore"),
            "erase": ("Удаление", "Erase"),
            "attested": ("Архив включён", "Enabled"),
            "consent": ("Согласие", "Consent"),
            "source": ("Источник", "Source"),
            "grant": ("Права", "Access"),
            "destination": ("Группа", "Destination"),
            "retry": ("Повтор", "Retry"),
            "pin_failed": ("Ошибка PIN", "Wrong PIN"),
            "pin_set": ("PIN создан", "PIN enabled"),
            "pin_remove": ("PIN снят", "PIN disabled"),
            "unlock": ("Разблокировка", "Unlocked"),
        }
        lines = [
            datetime.fromtimestamp(ts, UTC).strftime("%d.%m %H:%M")
            + " · "
            + tr(*titles.get(action, (action, action)))
            + " · "
            + str(actor)
            for action, actor, ts in data[:8]
        ]
        page(rows, offset, 8, len(data) > 8, lambda i: f"audit:{i}")
        return await show(
            tr("📋 Запросы и действия · UTC", "📋 Requests and actions · UTC")
            + "\n\n"
            + ("\n".join(lines) or "—"),
            rows,
            "security",
        )
    if op == "rights":
        rows.append([(tr("＋ Выдать доступ", "＋ Grant access"), "candidates:0")])
        for user, chat in data[:6]:
            title = str(chat) if chat else tr("админ групп", "group admin")
            rows.append([(f"✕  {user}  ·  {title}", f"ask:grant:{user}:{chat}:0")])
        title = tr(
            "👥 Доступ\nНажмите на разрешение для отзыва. Администратор групп не получает права читать архив.",
            "👥 Access\nTap a permission to revoke it. Group admins do not automatically get archive access.",
        )
    else:
        rows = [[(str(user), f"assign:0:{user}")] for user in data[:6]]
        title = tr(
            "Выберите пользователя или отправьте /grant ID ЧАТ. Для роли администратора укажите 0 вместо чата.",
            "Choose a user or send /grant ID CHAT. Use 0 for the group admin role.",
        )
    page(rows, offset, 6, len(data) > 6, lambda i: f"{op}:{i}")
    return await show(title, rows, "security" if op == "rights" else "rights:0")
