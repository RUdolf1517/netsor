"""Bounded polling with ordered acknowledgements and per-chat processing."""

import asyncio
import logging


def lane(update):
    """Changes to connection, permissions or settings separate ordered batches."""
    event = (
        update.business_message
        or update.edited_business_message
        or update.deleted_business_messages
    )
    if event:
        return event.chat.id
    msg = update.message or update.edited_message
    if msg and msg.chat.id < 0 and not (msg.text or "").startswith("/"):
        return msg.chat.id
    if msg and msg.chat.id > 0 and msg.text in ("/start", "/help", "/server"):
        return ("menu", msg.chat.id)
    return None


async def consume(fetch, handle, retry_after, has_media):
    offset = None
    pending = {}
    slots = asyncio.Semaphore(3)
    media_slot = asyncio.Semaphore(1)

    async def run(update, dependencies):
        for task in dependencies:
            await task
        while True:
            try:
                async with media_slot if has_media(update) else slots:
                    await handle(update)
                return
            except retry_after as error:
                await asyncio.sleep(error.retry_after + 1)
            except Exception:
                logging.warning("Input processing failed; retry in 5s")
                await asyncio.sleep(5)

    async with asyncio.TaskGroup() as group:
        while True:
            # Telegram acknowledges everything below offset, including other chats.
            while pending:
                uid = next(iter(pending))
                if not pending[uid][1].done():
                    break
                pending.pop(uid)[1].result()
                offset = uid + 1
            if len(pending) >= 100:
                await next(iter(pending.values()))[1]
                continue
            try:
                updates = await fetch(offset, 0 if pending else 25)
            except retry_after as error:
                await asyncio.sleep(error.retry_after + 1)
                continue
            except Exception:
                logging.warning("Input unavailable; retry in 5s")
                await asyncio.sleep(5)
                continue
            for update in updates:
                uid = update.update_id
                if uid in pending:
                    continue
                key = lane(update)
                dependencies = []
                for previous, task in reversed(pending.values()):
                    if key is None or previous is None or previous == key:
                        dependencies.append(task)
                        if key is not None:
                            break
                pending[uid] = (key, group.create_task(run(update, dependencies)))
                if len(pending) >= 100:
                    break
            if pending:
                await asyncio.wait([next(iter(pending.values()))[1]], timeout=1)
