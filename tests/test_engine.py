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

    async def test_contract_and_disk_pressure(self):
        from bot.ipc import StoragePressure, request

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(
                os.environ,
                NETSOR_OWNER_ID="123",
                NETSOR_RUNTIME_DIR=folder,
                NETSOR_DATABASE_PATH=folder + "/db",
                NETSOR_MIN_FREE_MIB="99999999999",
            ),
        ):
            await self.start_engine()
            self.assertTrue((await request(user_id=123, op="status"))["root"])
            with self.assertRaisesRegex(RuntimeError, "version"):
                await request(user_id=123, op="metrics", version=999)
            with self.assertRaises(ValueError):
                await rpc(123, "save", chat="invalid")
            # A malformed filter must never expand to the full archive.
            for field in ("chat", "event", "date", "id"):
                with self.assertRaises(ValueError):
                    await rpc(123, "list", **{field: []})
            with self.assertRaises(ValueError):
                await rpc(123, "overview", dialogs="false")
            with self.assertRaises(PermissionError):
                await rpc(456, "metrics")
            self.assertTrue((await rpc(123, "metrics"))["pressure"])
            with self.assertRaises(StoragePressure):
                await rpc(123, "inbox_put", update_id=12, payload="{}")
            self.assertEqual((await rpc(123, "inbox_read"))["events"], [])
            self.stop_engine(self.process)
            os.environ["NETSOR_MIN_FREE_MIB"] = "0"
            await self.start_engine()
            metrics = await rpc(123, "metrics")
            self.assertFalse(metrics["pressure"])
            self.assertEqual(metrics["protocol"], 2)
