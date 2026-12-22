import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot import maintenance
from bot.menu import private_action
from deployment import updates


class Updates(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(updates, "STATE", self.root))
        self.enterContext(patch.object(maintenance, "CONTROL", self.root))
        self.enterContext(patch.object(maintenance, "_pending", None))
        self.enterContext(patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_TOKEN": ""}))
        self.rev = "a" * 64
        self.version = f"1-{self.rev[:12]}-5"
        (self.root / "inbox").mkdir()
        for key, value in {
            "current": "v1",
            "mode": "docker",
            "staged": "",
            "check-status": "",
        }.items():
            (self.root / key).write_text(value)
        self.git = self.enterContext(patch.object(updates, "github"))
        self.run = self.enterContext(patch.object(updates.subprocess, "run"))
        self.success = {
            "workflow_runs": [
                dict(
                    head_sha=self.rev,
                    head_branch="main",
                    event="push",
                    path=".github/workflows/ci.yml",
                    head_repository={"full_name": updates.REPO},
                    conclusion="success",
                    id=5,
                )
            ]
        }

    def staged(self):
        (self.root / "staged").write_text(self.version)
        (self.root / "verified").write_text(f"{self.version} {self.rev}")

    def test_auto_requires_verified_head(self):
        self.staged()
        head = {"sha": self.rev}
        self.git.side_effect = [head, {"workflow_runs": []}]
        self.assertEqual(updates.stage(True), "waiting")
        self.git.side_effect = [head, self.success, {"sha": "b" * 64}]
        self.assertEqual(updates.stage(True), "changed")
        self.git.side_effect = [head, self.success]
        self.assertEqual(updates.stage(), "ready")
        self.run.assert_not_called()
        self.git.side_effect = [head, self.success, head]
        updates.check(True)
        self.run.assert_called_once_with(
            ["/usr/local/sbin/netsorctl", "auto", self.version, self.rev], check=True
        )
        self.assertEqual(maintenance.state("check-status"), "updated")

    def test_no_overwrite_or_unverified_activation(self):
        (self.root / "staged").write_text("manual")
        self.git.return_value = {"sha": self.rev}
        self.assertEqual(updates.stage(True), "manual")
        self.run.assert_not_called()

    def test_build_without_token(self):
        head = {"sha": self.rev}
        self.git.side_effect = [head, self.success, head]
        self.run.side_effect = lambda *a, **kw: self.staged()
        with (
            patch.object(updates, "source", return_value=self.root),
            patch.object(updates.tempfile, "TemporaryDirectory") as directory,
            patch.object(updates.shutil, "disk_usage") as disk,
        ):
            directory.return_value.__enter__.return_value = str(self.root)
            disk.return_value.free = 10 * 1024**3
            self.assertEqual(updates.stage(), "ready")
        call = self.run.call_args
        self.assertEqual(call.args[0], ["bash", "scripts/vps.sh", "docker", "stage"])
        self.assertEqual(call.kwargs["env"]["NETSOR_VERIFIED_REV"], self.rev)

    async def test_owner_trigger_and_notification(self):
        self.assertEqual(private_action(1, 1, "/update"), "update")
        self.assertEqual(private_action(2, 1, "/update"), "home")
        show = AsyncMock()
        with self.assertRaises(PermissionError):
            await maintenance.panel(2, 1, "update", [], show)
        marker = self.root / "inbox/check"
        self.assertFalse(marker.exists())
        for _ in range(2):
            await maintenance.panel(1, 1, "update", [], show)
        self.assertTrue(marker.is_dir())
        self.git.side_effect = [{"sha": self.rev}, self.success]
        self.staged()
        updates.check()
        self.run.assert_not_called()
        self.assertFalse(marker.exists())
        bot = AsyncMock()
        with patch.object(maintenance, "select", AsyncMock()):
            await maintenance.report(bot, 1)
            await maintenance.report(bot, 1)
        bot.send_message.assert_awaited_once()
        call = bot.send_message.await_args
        self.assertEqual(call.args[0], 1)
        self.assertEqual(
            call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
            "prepare:update",
        )

    def test_failure_is_visible(self):
        self.git.side_effect = OSError("network")
        with self.assertRaises(OSError):
            updates.check()
        self.assertEqual(maintenance.state("check-status"), "failed")
