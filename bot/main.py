import asyncio
import base64
import logging
import os
from pathlib import Path

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from . import commands, health, inbox, maintenance, receipts
from .i18n import select, tr
from .ipc import QuotaExceeded, rpc
from .menu import date, group, menu, private_action
from .records import attachment, board, capture

UPDATES = [
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
    "message",
    "edited_message",
    "callback_query",
]


async def notify(bot, uid, text):
    try:
        await bot.send_message(uid, text)
    except Exception:
        logging.warning("Notification unavailable")


async def process(bot, owner, u):
    if c := u.business_connection:
        if c.user.id == owner:
            await rpc(owner, "connect", origin=c.id if c.is_enabled else None)
            await notify(
                bot,
                owner,
                tr("Business подключён.", "Business connected.")
                if c.is_enabled
                else tr("Business отключён.", "Business disconnected."),
            )
        return
    if deleted := u.deleted_business_messages:
        for mid in deleted.message_ids:
            await rpc(
                owner,
                "deleted",
                origin=deleted.business_connection_id,
                chat=deleted.chat.id,
                mid=mid,
            )
        return
    if m := u.business_message or u.edited_business_message:
        if m.chat.type == "private" and m.business_connection_id:
            if not (await rpc(owner, "status"))["connected"]:
                connection = await bot.get_business_connection(m.business_connection_id)
                if connection.user.id != owner or not connection.is_enabled:
                    return
                await rpc(owner, "connect", origin=connection.id)
            await capture(bot, owner, m, bool(u.edited_business_message), u.update_id)
        return
    if q := u.callback_query:
        if (
            not q.message
            or q.message.chat.type != "private"
            or q.message.chat.id != q.from_user.id
            or not q.data
        ):
            return
        try:
            await bot.answer_callback_query(q.id)
        except TelegramBadRequest:
            pass
        await menu(bot, owner, q.from_user.id, q.data, q.message.message_id)
        return
    m = u.message or u.edited_message
    if not m or not m.from_user:
        return
    if m.chat.type == "private":
        if u.message and m.from_user.id == owner and m.text == "/retrycleanup":
            await rpc(owner, "cleanup_retry")
            await menu(bot, owner, owner, "inbox")
            return
        if u.message:
            await menu(bot, owner, m.from_user.id, private_action(m.from_user.id, owner, m.text))
    elif m.chat.type in ("group", "supergroup"):
        if (m.text or "").startswith("/"):
            if u.message:
                await group(bot, m, owner)
        elif (await rpc(owner, "status"))["destination"] != m.chat.id:
            await capture(bot, owner, m, bool(u.edited_message), u.update_id)


_quota_notice = 0


async def handle_update(bot, owner, u):
    archive = bool(
        u.business_message
        or u.edited_business_message
        or u.deleted_business_messages
        or u.business_connection
        or (
            (u.message or u.edited_message)
            and (u.message or u.edited_message).chat.id < 0
        )
    )
    try:
        actor = (
            u.callback_query.from_user
            if u.callback_query
            else (u.message.from_user if u.message else None)
        )
        if actor and (
            u.callback_query
            or u.message.chat.type == "private"
            or (u.message.text or "").startswith("/")
        ):
            await select(actor.id, actor.language_code)
        else:
            await select(owner)
        await process(bot, owner, u)
    except QuotaExceeded:
        global _quota_notice
        now = asyncio.get_running_loop().time()
        if now >= _quota_notice:
            _quota_notice = now + 3600
            await notify(
                bot,
                owner,
                tr(
                    "Лимит диалога 50 МиБ. Освободите место или подключите группу.",
                    "Chat limit of 50 MiB reached. Free space or connect a group.",
                ),
            )
        raise ValueError("quota") from None
    except TelegramRetryAfter:
        raise
    except (
        TelegramForbiddenError,
        TelegramBadRequest,
        ValueError,
        PermissionError,
    ):
        if archive:
            await notify(
                bot,
                owner,
                tr(
                    "Событие недоступно или файл превышает лимит.",
                    "Event unavailable or file too large.",
                ),
            )
            raise ValueError("unavailable event") from None
        else:
            uid = (
                u.callback_query.from_user.id if u.callback_query else u.message.chat.id
            )
            await notify(
                bot,
                uid,
                tr(
                    "Действие недоступно. Проверьте права и параметры.",
                    "Action unavailable. Check your permissions and parameters.",
                ),
            )
    except Exception:
        if archive:
            raise
        await notify(
            bot,
            u.callback_query.from_user.id if u.callback_query else owner,
            tr(
                "Ошибка обработки. Повторите позже.",
                "Processing failed. Try again later.",
            ),
        )


def has_media(update):
    msg = (
        update.business_message
        or update.edited_business_message
        or update.message
        or update.edited_message
    )
    return bool(msg and attachment(msg))


async def poll(bot, owner):
    await inbox.run(bot, owner, UPDATES, handle_update, has_media)


async def cleanup(bot, owner):
    for dest, mid in (await rpc(owner, "cleanup"))["rows"]:
        try:
            await bot.delete_message(dest, mid)
        except TelegramRetryAfter:
            # Respect the server's cooldown across the entire delivery loop.
            raise
        except (TelegramNetworkError, TelegramServerError, OSError):
            await rpc(owner, "defer_cleanup", chat=dest, mid=mid)
            continue
        except (TelegramBadRequest, TelegramForbiddenError) as error:
            missing = (
                isinstance(error, TelegramBadRequest)
                and "message to delete not found" in error.message.lower()
            )
            if not missing:
                deferred = await rpc(owner, "defer_cleanup", chat=dest, mid=mid)
                if deferred["first"]:
                    await notify(
                        bot,
                        owner,
                        tr(
                            "Удаление отложено. Проверьте права бота в архивной группе.",
                            "Deletion deferred. Check bot permissions in the archive group.",
                        ),
                    )
                continue
        await rpc(owner, "cleaned", chat=dest, mid=mid)


async def deliver(bot, owner, name):
    while True:
        try:
            await select(owner)
            path = receipts.journal(owner)
            await receipts.recover(rpc, owner, path)
            await cleanup(bot, owner)
            job = await rpc(owner, "next")
            if "id" not in job:
                await asyncio.sleep(3)
                continue
            key = job["id"]
            n = job["n"]
            chat = job["chat"]
            raw = base64.b64decode(job["data"])
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=tr("🔓 Открыть в боте", "🔓 Open in bot"),
                            url=f"https://t.me/{name}?start={key}",
                        )
                    ]
                ]
            )
            try:
                sent = await bot.send_document(
                    chat,
                    BufferedInputFile(raw, filename=f"{key}-{n + 1}.pgn"),
                    caption=f"🔐 NETSOR · {key}\n{date(job['created'])} · {n + 1}",
                    reply_markup=markup,
                    request_timeout=240,
                )
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
                await rpc(owner, "retry", id=key, n=n, attempt=job["attempt"])
                continue
            except Exception:
                await notify(
                    bot,
                    owner,
                    tr("Проверьте доставку ", "Check delivery of ")
                    + key
                    + tr(" в настройках.", " in Settings."),
                )
                await asyncio.sleep(5)
                continue
            receipt = await receipts.confirm(
                rpc, owner, path, "ack", id=key, n=n, mid=int(sent.message_id),
                chat=chat, attempt=job["attempt"],
            )
            if not receipt["accepted"]:
                continue
            if job["graphics"] and not n:
                try:
                    png = await asyncio.to_thread(board, raw, key)
                    photo = await bot.send_photo(
                        chat, BufferedInputFile(png, filename="board.png")
                    )
                    await receipts.confirm(
                        rpc, owner, path, "graphic", id=key, chat=chat, mid=int(photo.message_id)
                    )
                except Exception:
                    logging.warning("Board unavailable")
            await asyncio.sleep(3.2)
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except Exception:
            logging.warning("Delivery unavailable")
            await asyncio.sleep(5)


async def main():
    from dotenv import load_dotenv

    load_dotenv(".env", interpolate=False)
    owner = int(os.environ["NETSOR_OWNER_ID"])
    if not (await rpc(owner, "status")).get("crypto"):
        raise SystemExit("Engine crypto unavailable")
    session = None
    if url := os.getenv("NETSOR_BOT_API_URL"):
        session = AiohttpSession(api=TelegramAPIServer.from_base(url))
    async with Bot(
        os.getenv("NETSOR_BOT_TOKEN")
        or Path(os.environ["NETSOR_BOT_TOKEN_FILE"]).read_text().strip(),
        session=session,
    ) as bot:
        me = await bot.get_me()
        if os.environ.get("NETSOR_MANAGED") == "1":
            Path("/var/lib/netsor-control/inbox/online").mkdir(exist_ok=True)
        await asyncio.gather(
            poll(bot, owner),
            deliver(bot, owner, me.username),
            health.monitor(bot, owner),
            maintenance.monitor(bot, owner),
            commands.register(bot),
        )


if __name__ == "__main__":
    logging.disable(logging.INFO)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception:
        raise SystemExit("NETSOR startup failed") from None
