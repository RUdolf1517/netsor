import asyncio
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bot.ipc import rpc, settings


class EngineTest(unittest.IsolatedAsyncioTestCase):
    async def start_engine(self):
        process = subprocess.Popen(["target/debug/netsor-engine"])
        self.process = process
        self.addCleanup(self.stop_engine, process)
        for _ in range(250):
            self.assertIsNone(process.poll())
            try:
                return await settings(123)
            except (FileNotFoundError, ConnectionRefusedError):
                await asyncio.sleep(0.02)
        self.fail("engine unavailable")

    @staticmethod
    def stop_engine(process):
        process.terminate()
        process.wait(timeout=5)

    async def test_persistence(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(
                os.environ,
                NETSOR_RUNTIME_DIR=folder,
                NETSOR_OWNER_ID="123",
                NETSOR_DATABASE_PATH=folder + "/test.db",
                NETSOR_RETENTION_DAYS="30",
                NETSOR_MARKDOWN_THRESHOLD="2000",
            ),
        ):
            initial = await self.start_engine()
            await rpc(456, "language", lang="en")
            self.assertIsNone((await rpc(123, "language"))["lang"])
            self.assertEqual(initial["retention_days"], 30)
            with self.assertRaises(PermissionError):
                await settings(456, ("retention_days", 1))
            for invalid in [("id", 1), ("media", 2), ("retention_days", 0)]:
                with self.assertRaises(ValueError):
                    await settings(123, invalid)
            self.assertEqual(await settings(123), initial)
            await settings(123, ("retention_days", 60))
            self.stop_engine(self.process)
            self.assertEqual((await self.start_engine())["retention_days"], 60)
            self.assertEqual((await rpc(456, "language"))["lang"], "en")
            self.stop_engine(self.process)
