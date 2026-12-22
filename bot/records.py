import base64
import difflib
import hashlib
import html
import io
import json
import re
import shutil
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import BufferedInputFile, InputFile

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


def metadata(z, m, threshold, missing=None):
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
    if missing:
        meta.update(missing_media=missing, filename=None, mime=None)
    body = tr(
        f"# NETSOR · {m.message_id}\n\n- Чат {meta['chat_name']} ({m.chat.id})\n- Автор {meta['name']} ({meta['author']})\n- Время {meta['date']}\n- Версия {meta['edited'] or meta['date']}\n\n{m.md_text if text else ''}\n",
        f"# NETSOR · {m.message_id}\n\n- Chat {meta['chat_name']} ({m.chat.id})\n- Author {meta['name']} ({meta['author']})\n- Time {meta['date']}\n- Version {meta['edited'] or meta['date']}\n\n{m.md_text if text else ''}\n",
    )
    z.writestr(
        "metadata.json",
        json.dumps(meta, ensure_ascii=False),
        compress_type=zipfile.ZIP_DEFLATED,
    )
    if len(text) >= threshold:
        z.writestr("message.md", body, compress_type=zipfile.ZIP_DEFLATED)


def bundle(m, threshold, media=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        metadata(z, m, threshold)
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
    edit = dict(edit_mid=m.message_id, edit_revision=revision) if edited else {}
    if not (await rpc(owner, "check", **args, **edit))["allowed"]:
        return
    # For groups Telegram exposes a chat-level timer via getChat.
    if m.chat.id < 0:
        details = await bot.get_chat(m.chat.id)
        if details.message_auto_delete_time or details.has_protected_content:
            return
    cfg = await settings(owner)
    if not (cfg["deletions"] or cfg.get("edits") or cfg["dialog"]):
        return
    file = attachment(m)
    missing = None
    if file and not cfg["media"]:
        if not cfg["dialog"]:
            return
        missing = "disabled"
    with tempfile.TemporaryFile() as buf:
        if file and not missing:
            try:
                if file.file_size and file.file_size > 45_000_000:
                    raise MediaTooLarge("size")
                with zipfile.ZipFile(buf, "w") as z, z.open("media", "w") as out:
                    sink = LimitedWriter(out)
                    await bot.download(file, destination=sink, seek=False, timeout=180)
                    if file.file_size is not None and sink.size != file.file_size:
                        raise OSError("incomplete Telegram download")
            except (MediaTooLarge, TelegramBadRequest, TelegramForbiddenError) as error:
                if not cfg["dialog"]:
                    raise
                missing = "oversize" if isinstance(error, MediaTooLarge) else "unavailable"
                buf.seek(0)
                buf.truncate()
        with zipfile.ZipFile(buf, "a" if file and not missing else "w") as z:
            metadata(z, m, cfg["markdown_threshold"], missing)
        size = buf.tell()
        buf.seek(0)
        await rpc(
            owner,
            "save",
            **args,
            mid=m.message_id,
            revision=revision,
            edited=edited,
            album=m.media_group_id,
            media=file is not None and not missing,
            missing_media=missing is not None,
            size=size,
            upload=buf,
            index="\n".join(
                filter(None, (m.text or m.caption, None if missing else getattr(file, "file_name", None)))
            )
            if cfg.get("search")
            else None,
        )


class MediaTooLarge(ValueError):
    pass


class LimitedWriter:
    def __init__(self, dest):
        self.dest = dest
        self.size = 0

    def write(self, data):
        if self.size + len(data) > 45_000_000:
            raise MediaTooLarge("size")
        self.size += len(data)
        return self.dest.write(data)

    def flush(self):
        pass


class ArchivedFile(InputFile):
    def __init__(self, archive, name):
        super().__init__(filename=name)
        self.archive = archive

    async def read(self, bot):
        with self.archive.open("media") as stream:
            while chunk := stream.read(self.chunk_size):
                yield chunk


async def restore(bot, uid, entry):
    with tempfile.TemporaryFile() as buf:
        await rpc(uid, "restore", id=entry, stream=True, download=buf)
        await send_archive(bot, uid, entry, buf)


async def send_archive(bot, uid, entry, buf):
    with zipfile.ZipFile(buf) as z:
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
        if meta.get("missing_media"):
            await bot.send_message(uid, missing_label(meta), protect_content=True)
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
            sender = {
                "photo": "send_photo",
                "voice": "send_voice",
                "video_note": "send_video_note",
            }.get(meta["kind"])
            if sender:
                try:
                    await getattr(bot, sender)(
                        uid, ArchivedFile(z, name), protect_content=True
                    )
                    return
                except TelegramBadRequest:
                    # Telegram can reject a native preview. Keep the exact file.
                    pass
            await bot.send_document(uid, ArchivedFile(z, name), protect_content=True)


_DATA_GAME = re.compile(rb'(?m)^\[Shachofen "2"\]\r?\n\[Segment "[1-9][0-9]*"\]')


def board_position(pgn, entry=""):
    import chess.pgn

    # Segment zero can span several games. Only sample encrypted record games.
    digest = hashlib.sha256(entry.encode("ascii"))
    digest.update(pgn)
    seed = digest.digest()
    start = 0
    if pgn.startswith(b"[Shachofen "):
        first = _DATA_GAME.search(pgn)
        if first is None:
            raise ValueError("missing data segment")
        offset = first.start() + int.from_bytes(seed[:8], "big") % (len(pgn) - first.start())
        selected = _DATA_GAME.search(pgn, offset) or first
        start = selected.start()
    # Keep memory bounded even for multipart archives with thousands of games.
    sample = pgn[start : start + 65536].decode("utf8", errors="ignore")
    game = chess.pgn.read_game(io.StringIO(sample))
    if game is None or game.errors:
        raise ValueError("game")
    pos = game.board()
    moves = list(game.mainline_moves())
    if not moves:
        raise ValueError("empty game")
    lower = min(32, len(moves))
    upper = min(96, len(moves))
    ply = lower + int.from_bytes(seed[8:16], "big") % (upper - lower + 1)
    for move in moves[:ply]:
        pos.push(move)
    return pos


def board(pgn, entry=""):
    import cairosvg
    import chess.svg

    pos = board_position(pgn, entry)
    svg = chess.svg.board(pos, lastmove=pos.peek(), size=320)
    return cairosvg.svg2png(bytestring=svg.encode())


def missing_label(item):
    return tr("Вложение не сохранено", "Attachment not saved") + f" ({item['missing_media']})"


def transcript(items, fmt, scope="dialog"):
    previous = {}
    result = []
    # Sort album items by Telegram message ID and preserve revision order.
    if scope == "album":
        items = sorted(items, key=lambda m: (m["date"], m["message"]))
    for m in items:
        mid = m["message"]
        text = m["text"]
        if mid in previous and previous[mid] != text:
            m["diff"] = "\n".join(
                difflib.unified_diff(
                    previous[mid].splitlines(),
                    text.splitlines(),
                    fromfile="before",
                    tofile="after",
                    lineterm="",
                )
            )
        previous[mid] = text
        if fmt == "json":
            continue
        title = f"{m['edited'] or m['date']} · {m['name']} ({m['author']}) · #{mid}"
        if m.get("missing_media"):
            title += " · " + missing_label(m)
        if m["group"]:
            title += f" · Album {m['group']}"
        if fmt == "html":
            result.append(
                f"<article><h2>{html.escape(title)}</h2><pre>{html.escape(text)}</pre>"
            )
            if "diff" in m:
                result.append(f"<pre>{html.escape(m['diff'])}</pre>")
            if "attachment" in m:
                result.append(
                    f'<a download href="{html.escape(m["attachment"])}">Download</a>'
                )
            result.append("</article>")
        else:
            result.append(f"## {title}\n\n{text}")
            if "diff" in m:
                result.append("~~~diff\n" + m["diff"] + "\n~~~")
            if "attachment" in m:
                result.append(f"[{m['kind']}]({m['attachment']})")
    if fmt == "json":
        return json.dumps(items, ensure_ascii=False, indent=2).encode()
    if fmt == "html":
        result.insert(
            0,
            """<!doctype html><meta charset=utf-8><meta http-equiv=Content-Security-Policy content="default-src 'none'"><title>NETSOR</title>""",
        )
    return "\n\n".join(result).encode()


async def export_dialog(
    bot, uid, chat, fmt="md", start=0, end=2**63 - 1, scope="dialog", reference=""
):
    if fmt not in {"html", "md", "json"} or start >= end:
        raise ValueError
    items = []
    ids = []
    used = 0
    cursor = 0

    out = io.BytesIO()
    media = False
    limit = 49_000_000
    with zipfile.ZipFile(out, "w") as archive:
        while True:
            with tempfile.TemporaryFile() as tmp:
                row = await rpc(
                    uid,
                    "dialog",
                    chat=chat,
                    after=cursor,
                    scope=scope,
                    reference=reference,
                    download=tmp,
                    start=start,
                    end=end,
                )
                if "size" not in row:
                    break
                cursor = row["after"]
                with zipfile.ZipFile(tmp) as z:
                    m = json.loads(z.read("metadata.json"))
                    items.append(m)
                    if "id" in row:
                        ids.append(row["id"])
                    used += z.getinfo("metadata.json").file_size
                    if "media" in z.namelist():
                        media = True
                        suffix = Path(m["filename"] or "").suffix
                        if not suffix[1:].isalnum() or len(suffix) > 12:
                            suffix = ".bin"
                        name = f"media/{cursor}{suffix}"
                        m["attachment"] = name
                        if out.tell() + used + z.getinfo("media").file_size > limit:
                            raise OverflowError
                        with z.open("media") as src, archive.open(name, "w") as dst:
                            shutil.copyfileobj(src, dst, 65536)
                if out.tell() + used > limit:
                    raise OverflowError
        if not cursor:
            return await bot.send_message(
                uid,
                tr(
                    "В выбранном диапазоне нет доступных сообщений.",
                    "No available messages in the selected range.",
                ),
            )
        body = transcript(items, fmt, scope)
        if media:
            archive.writestr("dialog." + fmt, body)
    raw = out.getvalue() if media else body
    if len(raw) > limit:
        raise OverflowError
    if ids:
        await rpc(uid, "dialog", chat=chat, verify=ids)
    await rpc(uid, "interactive")
    await bot.send_document(
        uid,
        BufferedInputFile(raw, filename=f"{scope}-{chat}." + ("zip" if media else fmt)),
        protect_content=True,
    )
