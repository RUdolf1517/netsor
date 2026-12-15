import asyncio
import unittest
from types import SimpleNamespace

from bot.scheduler import consume


def event(uid, chat):
    return SimpleNamespace(
        update_id=uid,
        business_message=SimpleNamespace(chat=SimpleNamespace(id=chat)) if chat else None,
        edited_business_message=None,
        deleted_business_messages=None,
        message=None,
        edited_message=None,
    )


class Scheduler(unittest.IsolatedAsyncioTestCase):
    async def test_order_and_ack(self):
        updates = [event(i, chat) for i, chat in enumerate([1, 1, 2, None, 3], 10)]
        release = asyncio.Event()
        repeated = asyncio.Event()
        complete = asyncio.Event()
        started = []
        offsets = []

        async def fetch(offset, timeout):
            offsets.append(offset)
            if offset == 15:
                complete.set()
                await asyncio.Future()
            if len(offsets) == 2:
                repeated.set()
            return [u for u in updates if u.update_id >= (offset or 0)]

        async def handle(update):
            started.append(update.update_id)
            if update.update_id == 10:
                await release.wait()

        task = asyncio.create_task(consume(fetch, handle, TimeoutError, lambda u: u.update_id == 10))
        try:
            await asyncio.wait_for(repeated.wait(), 3)
            self.assertEqual(started, [10, 12])
            self.assertEqual(offsets, [None, None])
            release.set()
            await asyncio.wait_for(complete.wait(), 3)
            self.assertEqual(started, [10, 12, 11, 13, 14])
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
