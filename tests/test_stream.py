import asyncio
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from bot.ipc import rpc


class Stream(unittest.IsolatedAsyncioTestCase):
    async def test_length_checked_before_connect(self):
        with patch("bot.ipc.asyncio.open_unix_connection") as connect:
            for size in (-1, 0, 1, 3, 46 * 1024 * 1024 + 1):
                with self.assertRaises(ValueError):
                    await rpc(1, "save", size=size, upload=io.BytesIO(b"ab"))
            connect.assert_not_called()

    async def test_binary_frames(self):
        data = bytes(range(256)) * 1025
        received = []

        async def serve(reader, writer):
            try:
                request = json.loads(await reader.readline())
                if request["op"] == "save":
                    writer.write(b'{"ready":true}\n')
                    received.append(await reader.readexactly(request["size"]))
                    writer.write(b'{"added":1}\n')
                else:
                    writer.write(json.dumps({"size": len(data)}).encode() + b"\n")
                    writer.write(data)
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, NETSOR_RUNTIME_DIR=d):
            async with await asyncio.start_unix_server(serve, d + "/engine.sock"):
                result = await rpc(1, "save", size=len(data), upload=io.BytesIO(data))
                self.assertEqual(result["added"], 1)
                self.assertEqual(received, [data])
                target = io.BytesIO()
                await rpc(1, "restore", stream=True, download=target)
                self.assertEqual(target.read(), data)
