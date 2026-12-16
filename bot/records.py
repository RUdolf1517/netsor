import base64
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from aiogram.types import BufferedInputFile

from .i18n import tr
from .ipc import rpc, settings

MEDIA = (
    "photo",
    "video",
    "animation",
    "document",
    "voice",
    "video_note",
    "audio",
    "sticker",
)


def attachment(m):
    if m.photo:
        return m.photo[-1]
    return next((getattr(m, k) for k in MEDIA[1:] if getattr(m, k)), None)


def eligible(m):
    if (
        not m.from_user
        or m.sender_chat
        or m.has_protected_content
        or getattr(m.chat, "has_protected_content", False)
        or m.paid_media
    ):
        return False
    if (
        getattr(m.chat, "message_auto_delete_time", 0)
        or m.message_auto_delete_timer_changed
    ):
        return False
    file = attachment(m)
    for obj in (m, file):
        if any(
            getattr(obj, k, None)
            for k in (
                "ttl_seconds",
                "ttl_period",
                "view_once",
                "is_view_once",
                "self_destruct_time",
            )
        ):
            return False
    return bool(m.text or file)


def bundle(m, threshold, media=None):
    text = m.text or m.caption or ""
    file = attachment(m)
    meta = dict(
        chat=m.chat.id,
        chat_name=m.chat.title or m.chat.full_name,
        author=m.from_user.id,
        name=m.from_user.full_name,
        message=m.message_id,
        date=m.date.isoformat(),
        edited=(
            m.edit_date
            if isinstance(m.edit_date, datetime)
            else datetime.fromtimestamp(m.edit_date, UTC)
        ).isoformat()
        if m.edit_date
        else None,
        group=m.media_group_id,
        kind=m.content_type,
        text=text,
        entities=[
            e.model_dump(mode="json", exclude_none=True)
            for e in (m.entities or m.caption_entities or [])
        ],
        filename=getattr(file, "file_name", None),
        mime=getattr(file, "mime_type", None),
    )
    body = tr(
        f"# NETSOR · {m.message_id}\n\n- Чат {meta['chat_name']} ({m.chat.id})\n- Автор {meta['name']} ({meta['author']})\n- Время {meta['date']}\n- Версия {meta['edited'] or meta['date']}\n\n{m.md_text if text else ''}\n",
        f"# NETSOR · {m.message_id}\n\n- Chat {meta['chat_name']} ({m.chat.id})\n- Author {meta['name']} ({meta['author']})\n- Time {meta['date']}\n- Version {meta['edited'] or meta['date']}\n\n{m.md_text if text else ''}\n",
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("metadata.json", json.dumps(meta, ensure_ascii=False))
        if len(text) >= threshold:
            z.writestr("message.md", body)
        if media is not None:
            z.writestr("media", media, compress_type=zipfile.ZIP_STORED)
    return base64.b64encode(buf.getvalue()).decode()


async def capture(bot, owner, m, edited, revision):
    if timer := m.message_auto_delete_timer_changed:
        await rpc(
            owner,
            "timer",
            chat=m.chat.id,
            origin=m.business_connection_id or "",
            on=timer.message_auto_delete_time > 0,
        )
        return
    if not eligible(m):
        return
    args = dict(
        chat=m.chat.id, origin=m.business_connection_id or "", author=m.from_user.id
    )
    if m.chat.id > 0 and m.business_connection_id:
        await rpc(
            owner,
            "discover",
            chat=m.chat.id,
            origin=m.business_connection_id,
            label=m.chat.full_name or "",
        )
    if not (await rpc(owner, "check", **args))["allowed"]:
        return
    # For groups Telegram exposes a chat-level timer via getChat.
    if m.chat.id < 0:
        details = await bot.get_chat(m.chat.id)
        if details.message_auto_delete_time or details.has_protected_content:
            return
    cfg = await settings(owner)
    if not (cfg["deletions"] or cfg["dialog"]):
        return
    media = None
    file = attachment(m)
    if file:
        if not cfg["media"]:
            return
        if file.file_size and file.file_size > 45_000_000:
            raise ValueError("size")
        media = (await bot.download(file, timeout=180)).getvalue()
        if len(media) > 45_000_000:
            raise ValueError("size")
    await rpc(
        owner,
        "save",
        **args,
        mid=m.message_id,
        revision=revision,
        edited=edited,
        media=media is not None,
        data=bundle(m, cfg["markdown_threshold"], media),
    )


async def restore(bot, uid, entry):
    result = await rpc(uid, "restore", id=entry)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["data"]))) as z:
        meta = json.loads(z.read("metadata.json"))
        if "message.md" in z.namelist():
            await bot.send_document(
                uid,
                BufferedInputFile(z.read("message.md"), filename=entry + ".md"),
                protect_content=True,
            )
        elif meta["text"]:
            await bot.send_message(
                uid, meta["text"], protect_content=True, disable_web_page_preview=True
            )
        if "media" in z.namelist():
            name = Path(
                meta["filename"]
                or (
                    entry
                    + "."
                    + {
                        "photo": "jpg",
                        "voice": "ogg",
                        "video": "mp4",
                        "video_note": "mp4",
                        "sticker": "webp",
                    }.get(meta["kind"], "bin")
                )
            ).name
            await bot.send_document(
                uid,
                BufferedInputFile(z.read("media"), filename=name),
                protect_content=True,
            )


def board(pgn):
    import cairosvg
    import chess.pgn
    import chess.svg

    game = chess.pgn.read_game(io.StringIO(pgn[:65536].decode("utf8", errors="ignore")))
    if not game or game.errors:
        raise ValueError("game")
    pos = game.board()
    for i, move in enumerate(game.mainline_moves()):
        pos.push(move)
        if i == 23:
            break
    return cairosvg.svg2png(bytestring=chess.svg.board(pos, size=320).encode())


async def export_dialog(bot, uid, chat):
    cursor = 0
    body = io.BytesIO()
    out = io.BytesIO()
    media = False
    limit = 49_000_000
    with zipfile.ZipFile(out, "w") as archive:
        while True:
            row = await rpc(uid, "dialog", chat=chat, after=cursor)
            if "data" not in row:
                break
            cursor = row["after"]
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(row.pop("data")))) as z:
                m = json.loads(z.read("metadata.json"))
                body.write(
                    f"## {m['edited'] or m['date']} · {m['name']} ({m['author']}) · #{m['message']}\n\n{m['text']}\n\n".encode()
                )
                if "media" in z.namelist():
                    media = True
                    suffix = Path(m["filename"] or "").suffix
                    if not suffix[1:].isalnum() or len(suffix) > 12:
                        suffix = ".bin"
                    name = f"media/{cursor}{suffix}"
                    body.write(f"[{m['kind']}]({name})\n\n".encode())
                    archive.writestr(name, z.read("media"))
            if out.tell() + body.tell() > limit:
                raise OverflowError
        if not cursor:
            return await bot.send_message(
                uid,
                tr(
                    "В режиме полного диалога ещё нет сообщений.",
                    "No messages captured in full dialog mode yet.",
                ),
            )
        if media:
            archive.writestr("dialog.md", body.getvalue())
    raw = (out if media else body).getvalue()
    if len(raw) > limit:
        raise OverflowError
    await rpc(uid, "interactive")
    await bot.send_document(
        uid,
        BufferedInputFile(raw, filename=f"dialog-{chat}." + ("zip" if media else "md")),
        protect_content=True,
    )
