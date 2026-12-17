"""Exercise the actual controller with a temporary host tree and service doubles."""

import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path


class Host(unittest.TestCase):
    def test_update_and_rollback(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            state = root / "control"
            app = root / "app"
            data = root / "data"
            for d in [
                state / "inbox",
                app / "releases/v1",
                app / "releases/v2",
                data,
                root / "backups",
                root / "bin",
            ]:
                d.mkdir(parents=True)
            (app / "current").symlink_to(app / "releases/v1")
            for name, val in dict(
                current="v1", staged="v2", mode="native", result=""
            ).items():
                (state / name).write_text(val)
            db = data / "archive.db"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE example(t TEXT)")
                conn.execute("INSERT INTO example VALUES ('original')")
            conn.close()
            controller = Path("scripts/netsorctl").read_text()
            for old, new in [
                ("/var/lib/netsor-control", state),
                ("/var/lib/netsor", data),
                ("/opt/netsor", app),
                ("/var/backups/netsor", root / "backups"),
                ("/run/netsor-maintenance.lock", root / "lock"),
            ]:
                controller = controller.replace(old, str(new))
            controller = controller.replace("runuser -u netsor -- ", "").replace(
                "-o netsor -g netsor ", ""
            )
            (root / "controller").write_text(controller)
            for name, body in {
                "sleep": "exit 0",
                "mkdir": """if [[ -f fail-backup && $* == *backups* ]]; then exit 1; fi
                exec /bin/mkdir "$@" """,
                "ln": """if [[ -f fail-link && $* == */v2* ]]; then exit 1; fi
                exec /bin/ln "$@" """,
                "systemctl": """if [[ $1 == stop ]]; then
                rmdir control/inbox/online 2>/dev/null || true
                elif [[ $1 == start ]]; then
                if [[ -f fail && $(readlink app/current) == */v2 ]]; then
                    echo broken > data/archive.db
                    exit 1
                fi
                mkdir -p control/inbox/online
                fi""",
            }.items():
                script = root / "bin" / name
                script.write_text("#!/bin/bash\n" + body + "\n")
                script.chmod(0o700)

            def dispatch(request):
                (state / "inbox" / request).mkdir()
                return subprocess.run(
                    ["bash", "controller", "dispatch"],
                    cwd=root,
                    env={
                        **os.environ,
                        "PATH": str(root / "bin") + ":" + os.environ["PATH"],
                    },
                    check=False,
                ).returncode

            online = state / "inbox/online"
            online.mkdir()
            for fault in ("fail-backup", "fail-link"):
                (root / fault).touch()
                self.assertNotEqual(dispatch("update-v2"), 0)
                self.assertEqual((state / "result").read_text().strip(), "failed")
                self.assertEqual((app / "current").resolve().name, "v1")
                self.assertTrue(online.is_dir())
                (root / fault).unlink()

            (root / "fail").touch()
            self.assertEqual(dispatch("update-v2"), 1)
            self.assertEqual((state / "result").read_text().strip(), "rollback")
            self.assertEqual((app / "current").resolve().name, "v1")
            with sqlite3.connect(db) as conn:
                self.assertEqual(
                    conn.execute("SELECT t FROM example").fetchone()[0], "original"
                )
            conn.close()
            (root / "fail").unlink()
            self.assertEqual(dispatch("update-v2"), 0)
            self.assertEqual((app / "current").resolve().name, "v2")
            self.assertEqual((state / "current").read_text().strip(), "v2")
            self.assertEqual(dispatch("restart"), 0)
