import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import (
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.methods import DeleteMessage
from aiogram.types import Update

from bot import guard, inbox, main


def outgoing(uid, edited=False):
    return Update.model_validate(
        {
            "update_id": uid,
            "edited_business_message" if edited else "business_message": {
                "message_id": uid,
                "date": 1740000000,
                "business_connection_id": "test",
                "chat": {"type": "private", "id": 2, "first_name": "Chat"},
                "from": {"id": 1, "is_bot": False, "first_name": "Owner"},
                "text": "synthetic",
            },
        }
    )


class DeliveryOrder(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_does_not_block_next_document(self):
        runtime = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, NETSOR_RUNTIME_DIR=runtime, NETSOR_MANAGED="0"))
        method = DeleteMessage(chat_id=-1, message_id=1)
        for error in (
            TimeoutError(),
            ConnectionResetError(),
            TelegramNetworkError(method=method, message="offline"),
            TelegramServerError(method=method, message="unavailable"),
        ):
            with self.subTest(error=type(error)):
                bot = AsyncMock()
                bot.delete_message.side_effect = [error, True]
                with (
                    patch("bot.main.select", new_callable=AsyncMock),
                    patch("bot.main.rpc", new_callable=AsyncMock) as rpc,
                    patch("bot.main.asyncio.sleep", side_effect=asyncio.CancelledError),
                ):
                    rpc.side_effect = [
                        {"rows": [[-1, 1], [-1, 2]]},
                        {"first": True},
                        {},
                        dict(
                            id="x",
                            n=0,
                            chat=-1,
                            data="eA==",
                            created=1,
                            attempt=1,
                            graphics=False,
                        ),
                        {"accepted": True},
                    ]
                    with self.assertRaises(asyncio.CancelledError):
                        await main.deliver(bot, 1, "test")
                    self.assertEqual(
                        [
                            (c.args[1], c.kwargs.get("mid"))
                            for c in rpc.await_args_list[:4]
                        ],
                        [
                            ("cleanup", None),
                            ("defer_cleanup", 1),
                            ("cleaned", 2),
                            ("next", None),
                        ],
                    )
                    bot.send_document.assert_awaited_once()

    async def test_rate_limit_still_propagates(self):
        bot = AsyncMock()
        bot.delete_message.side_effect = TelegramRetryAfter(
            method=DeleteMessage(chat_id=-1, message_id=1),
            message="wait",
            retry_after=12,
        )
        with patch("bot.main.rpc", return_value={"rows": [[-1, 1]]}) as rpc:
            with self.assertRaises(TelegramRetryAfter):
                await main.cleanup(bot, 1)
            rpc.assert_awaited_once_with(1, "cleanup")

    async def test_ordered_dialog_toggle(self):
        for enabled in (True, False):
            for split in (True, False):
                with self.subTest(enabled=enabled, split=split):
                    token = guard.confirmation(1, f"set:dialog:{int(enabled)}")
                    change = Update.model_validate(
                        {
                            "update_id": 11,
                            "callback_query": {
                                "id": "test",
                                "chat_instance": "chat",
                                "data": token,
                                "from": {
                                    "id": 1,
                                    "is_bot": False,
                                    "first_name": "Owner",
                                },
                            },
                        }
                    )
                    before = [outgoing(10), change]
                    after = [outgoing(12), outgoing(13, edited=True)]
                    batches = [before, after] if split else [before + after]
                    bot = AsyncMock()
                    bot.get_updates.side_effect = [*batches, asyncio.CancelledError()]
                    cfg = {"dialog": not enabled}
                    received = []
                    handled = []

                    async def rpc(uid, op, **args):
                        if op == "inbox_put":
                            received.append(
                                inbox.Work(len(received) + 1, args["payload"])
                            )
                        return {"claimed": True}

                    async def handle(bot, owner, update):
                        if update.callback_query:
                            guard.consume(owner, token.split(":")[1])
                            cfg["dialog"] = enabled
                        else:
                            handled.append(update.update_id)

                    with (
                        patch("bot.inbox.settings", return_value=cfg),
                        patch("bot.inbox.rpc", side_effect=rpc),
                    ):
                        with self.assertRaises(asyncio.CancelledError):
                            await inbox.receive(bot, 1, [], asyncio.Event())
                        self.assertEqual(
                            bot.get_updates.await_args.kwargs["offset"], 14
                        )
                        for work in received:
                            await inbox.dispatch_work(bot, 1, handle, work)
                    self.assertEqual(handled, [12, 13] if enabled else [10])
