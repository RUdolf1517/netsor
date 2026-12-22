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
                "mv": """dest=${!#}
                if [[ $dest == */control/* && -f fail-${dest##*/} && -d control/inbox/online ]]; then
                    if [[ $dest != */result ]] || grep -qx done "$2"; then
                        rm "fail-${dest##*/}"
                        exit 1
                    fi
                fi
                exec /bin/mv "$@" """,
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
            (state / "verified").write_text("v2 " + "a" * 64)
            def auto(rev):
                return subprocess.run(
                    ["bash", "controller", "auto", "v2", rev], cwd=root,
                    env={**os.environ,"PATH":str(root / "bin")+":"+os.environ["PATH"]},
                ).returncode
            self.assertNotEqual(auto("b" * 64), 0)
            self.assertEqual((state / "result").read_text().strip(), "failed")
            self.assertEqual(auto("a" * 64), 1)
            self.assertEqual((state / "result").read_text().strip(), "rollback")
            self.assertEqual((app / "current").resolve().name, "v1")
            with sqlite3.connect(db) as conn:
                self.assertEqual(
                    conn.execute("SELECT t FROM example").fetchone()[0], "original"
                )
            conn.close()
            (root / "fail").unlink()
            (state / ".current").mkdir()
            for field in ("current", "staged", "result"):
                (root / f"fail-{field}").touch()
                self.assertEqual(dispatch("update-v2"), 0)
                self.assertFalse((root / f"fail-{field}").exists())
                self.assertEqual((state / "current").read_text().strip(), "v2")
                self.assertEqual((state / "staged").read_text().strip(), "")
                self.assertEqual((state / "result").read_text().strip(), "done")
                self.assertTrue(online.is_dir())
                (app / "current").unlink()
                (app / "current").symlink_to(app / "releases/v1")
                (state / "current").write_text("v1")
                (state / "staged").write_text("v2")
            # Recreate an interruption after the candidate has gone online.
            (app / "current").unlink()
            (app / "current").symlink_to(app / "releases/v2")
            (state / "result").write_text("busy")
            with sqlite3.connect(db) as conn:
                conn.execute("UPDATE example SET t='candidate'")
            snapshots = list((root / "backups").iterdir())
            self.assertEqual(dispatch("update-v2"), 0)
            self.assertEqual(list((root / "backups").iterdir()), snapshots)
            self.assertFalse((state / "staged").read_text().strip())
            self.assertEqual((state / "result").read_text().strip(), "done")
            with sqlite3.connect(db) as conn:
                self.assertEqual(conn.execute("SELECT t FROM example").fetchone(), ("candidate",))
            self.assertEqual((app / "current").resolve().name, "v2")
            self.assertEqual((state / "current").read_text().strip(), "v2")
            self.assertEqual(dispatch("restart"), 0)

    def test_docker_stage_retry(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state = root / "control"
        releases = root / "app/releases"
        for directory in (state, releases / "v1", root / "scripts"):
            directory.mkdir(parents=True)
        (root / "app/current").symlink_to(releases / "v1")
        (state / "current").write_text("v1")
        (state / "mode").write_text("docker")
        (state / "staged").touch()
        script = Path("scripts/install.sh").read_text().replace("$EUID", "0")
        for old, new in [
            ("/var/lib/netsor-control", state),
            ("/opt/netsor", root / "app"),
            ("/run/netsor-maintenance.lock", root / "lock"),
        ]:
            script = script.replace(old, str(new))
        (root / "scripts/install.sh").write_text(script)
        for tool, cmd in {
            "docker": "echo called >> calls; [ $1 = tag ] || test ! -f fail",
            "id": "echo 1000",
        }.items():
            (root / tool).write_text("#!/bin/sh\n" + cmd + "\n")
            (root / tool).chmod(0o755)

        def stage(version="v2"):
            return subprocess.run(
                ["bash", "scripts/install.sh", "docker", "stage", version, "a"*64],
                cwd=root, env=dict(os.environ, PATH=f"{root}:/usr/bin:/bin"),
                capture_output=True,
            ).returncode

        (root / "fail").touch()
        self.assertNotEqual(stage(), 0)
        (root / "fail").unlink()
        self.assertNotEqual(stage(), 0)  # missing compose.yaml
        self.assertEqual(list(releases.iterdir()), [releases / "v1"])
        (root / "compose.yaml").write_text("services: {}")
        (state / ".staged").mkdir()
        self.assertNotEqual(stage(), 0)
        self.assertTrue((releases / "v2/compose.env").is_file())
        (state / ".staged").rmdir()
        self.assertEqual(stage(), 0)
        self.assertEqual((state / "staged").read_text().strip(), "v2")
        calls = (root / "calls").read_text()
        self.assertNotEqual(stage("v1"), 0)
        self.assertEqual((root / "calls").read_text(), calls)
