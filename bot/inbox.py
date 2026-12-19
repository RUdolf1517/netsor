"""Receive durably before acknowledging Telegram. Never replay claimed controls."""

import asyncio
import errno
import logging

from aiogram.exceptions import (
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import Update

from .guard import is_dialog_confirmation
from .ipc import StoragePressure, rpc, settings
from .scheduler import consume


class Work:
    def __init__(self, seq, payload):
        self.update_id = seq
        self.original = Update.model_validate_json(payload)

    def __getattr__(self, key):
        return getattr(self.original, key)


def outgoing(update, owner):
    msg = update.business_message or update.edited_business_message
    return bool(
        msg
        and msg.from_user
        and msg.from_user.id == owner
        and not msg.message_auto_delete_timer_changed
    )


def urgent(update, owner):
    m = update.message
    if not (
        m
        and m.chat.type == "private"
        and m.from_user
        and not m.sender_chat
        and m.from_user.id == m.chat.id
    ):
        return False
    cmd = (m.text or "").partition(" ")[0].partition("@")[0]
    return cmd == "/stop" or (
        m.chat.id == owner
        and cmd
        in {
            "/health",
            "/server",
            "/inbox",
            "/queue",
            "/diagnostics",
        }
    )


async def enqueue(owner, update):
    await rpc(
        owner,
        "inbox_put",
        update_id=update.update_id,
        payload=update.model_dump_json(
            exclude_unset=True, exclude_none=True, by_alias=True
        ),
    )


async def receive(bot, owner, allowed, wake, transitions=None):
    async with asyncio.timeout(360) as watchdog:
        await receive_loop(bot, owner, allowed, wake, watchdog, transitions)


async def receive_loop(bot, owner, allowed, wake, watchdog, transitions=None):
    if transitions is None:
        transitions = set()
    offset = None
    while True:
        try:
            updates = await bot.get_updates(
                offset=offset, timeout=25, allowed_updates=allowed, request_timeout=40
            )
            if not updates:
                watchdog.reschedule(asyncio.get_running_loop().time() + 360)
            for position, update in enumerate(updates):
                # Register before inbox_put can wake a concurrent consumer.
                # Confirmation tokens are process-local and expire on restart.
                callback = update.callback_query
                if (
                    callback
                    and callback.from_user.id == owner
                    and is_dialog_confirmation(owner, callback.data)
                ):
                    transitions.add(update.update_id)
                if (
                    outgoing(update, owner)
                    and not transitions
                    and not (await settings(owner))["dialog"]
                ):
                    offset = update.update_id + 1
                    watchdog.reschedule(asyncio.get_running_loop().time() + 360)
                    continue
                try:
                    await enqueue(owner, update)
                except StoragePressure:
                    # Keep the Telegram offset at the first uncommitted event.
                    # Only admit restrictive withdrawals and diagnostics ahead.
                    for later in updates[position + 1 :]:
                        if urgent(later, owner):
                            await enqueue(owner, later)
                    raise
                offset = update.update_id + 1
                wake.set()
                watchdog.reschedule(asyncio.get_running_loop().time() + 360)
        except TelegramRetryAfter as error:
            watchdog.reschedule(
                asyncio.get_running_loop().time() + 360 + error.retry_after
            )
            await asyncio.sleep(error.retry_after + 1)
        except Exception as error:
            logging.warning(
                "Inbox unavailable (%s); Telegram offset retained", type(error).__name__
            )
            await asyncio.sleep(5)


async def dispatch_work(bot, owner, handle, work):
    seq = work.update_id
    update = work.original
    msg = update.message or update.edited_message
    control = update.callback_query or (
        msg and (msg.chat.id > 0 or (msg.text or "").startswith("/"))
    )
    # Commit an idempotent withdrawal before claiming the one-shot UI action.
    if (
        update.message
        and msg.from_user
        and not msg.sender_chat
        and (msg.text or "").partition(" ")[0].partition("@")[0] == "/stop"
        and (msg.chat.id < 0 or msg.chat.id == msg.from_user.id)
    ):
        await rpc(msg.from_user.id, "consent", chat=msg.chat.id, on=False)
    if control and not (await rpc(owner, "inbox_claim", seq=seq))["claimed"]:
        return
    try:
        # A queued confirmation may have enabled, disabled or failed to
        # change dialog capture. Decide in scheduler order before discovery.
        if not outgoing(update, owner) or (await settings(owner))["dialog"]:
            await handle(bot, owner, update)
    except Exception as error:
        if control:
            logging.warning("Control outcome uncertain; inspect /inbox")
            return
        if isinstance(error, OSError) and error.errno in (
            errno.ENOSPC,
            errno.EDQUOT,
        ):
            raise
        if isinstance(
            error,
            TelegramRetryAfter
            | TelegramNetworkError
            | TelegramServerError
            | StoragePressure
            | TimeoutError
            | ConnectionError,
        ):
            raise
        message = update.business_message or update.edited_business_message or msg
        barrier = bool(
            update.business_connection
            or (message and message.message_auto_delete_timer_changed)
        )
        result = await rpc(
            owner,
            "inbox_error",
            seq=seq,
            barrier=barrier,
            permanent=isinstance(error, PermissionError | ValueError),
        )
        if result.get("failed"):
            logging.warning("Archive event failed; inspect /inbox")
            return
        raise
    await rpc(owner, "inbox_done", seq=seq)


async def read_work(owner, offset=0, priority=False):
    batch = await rpc(owner, "inbox_read", seq=offset, priority=priority)
    result = []
    for seq, payload in batch["events"]:
        try:
            work = Work(seq, payload)
            if not any(
                (
                    work.business_connection,
                    work.business_message,
                    work.edited_business_message,
                    work.deleted_business_messages,
                    work.message,
                    work.edited_message,
                    work.callback_query,
                )
            ):
                raise ValueError
            if priority and not urgent(work.original, owner):
                raise ValueError
        except ValueError:
            await rpc(owner, "inbox_invalid", seq=seq)
            if not priority:
                break
            continue
        result.append(work)
    return result


async def diagnostics(bot, owner, handle):
    # Independent of the media semaphore, scheduler barriers and read window.
    while True:
        try:
            batch = await read_work(owner, priority=True)
            for work in batch:
                await dispatch_work(bot, owner, handle, work)
            if not batch:
                await asyncio.sleep(1)
        except Exception:
            logging.warning("Priority inbox unavailable")
            await asyncio.sleep(2)


async def run(bot, owner, allowed, handle, has_media):
    wake = asyncio.Event()
    transitions = set()

    async def fetch(offset, timeout):
        wake.clear()
        rows = await read_work(owner, offset or 0)
        if not rows:
            try:
                await asyncio.wait_for(wake.wait(), timeout or 0.1)
            except TimeoutError:
                pass
        return rows

    async def dispatch(work):
        await dispatch_work(bot, owner, handle, work)
        transitions.discard(work.original.update_id)

    async with asyncio.TaskGroup() as group:
        group.create_task(receive(bot, owner, allowed, wake, transitions))
        group.create_task(diagnostics(bot, owner, handle))
        group.create_task(consume(fetch, dispatch, TelegramRetryAfter, has_media))
