"""Exercise the pipe installer without network access or changes to the host."""

import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(
            os.environ,
            PATH=f"{self.root}:/usr/bin:/bin",
            TMPDIR=tmp.name,
            TEST_ROOT=tmp.name,
        )
        # Isolate all deployment paths. Only the real bootstrap and vps.sh run.
        self.launcher = self.root / "launch"
        self.launcher.write_text(
            Path("install.sh").read_text().replace("/var/lib/netsor-control", tmp.name)
        )
        for tool, body in {
            "curl": 'cp "$TEST_ROOT/source.tar.gz" "${!#}"',
            "git": 'touch "$TEST_ROOT/git-called"; exit 1',
            "docker": "exit 0",
            "systemctl": 'echo "$@" >> "$TEST_ROOT/systemctl.log"',
            "sudo": 'exec "$@"',
            "cargo": "exit 0",
            "python3.12": "exit 0",
        }.items():
            f = self.root / tool
            f.write_text("#!/bin/bash\n" + body + "\n")
            f.chmod(0o755)
        self.source = self.root / "netsor-main"
        scripts = self.source / "scripts"
        scripts.mkdir(parents=True)
        (self.source / "Cargo.toml").write_text('version = "1.0"\n')
        (scripts / "vps.sh").write_bytes(Path("scripts/vps.sh").read_bytes())
        for name in ("codec-source.sh", "build-codec.sh", "netsorctl"):
            (scripts / name).write_text("#!/bin/bash\nexit 0\n")
        (scripts / "install.sh").write_text("""#!/bin/bash
set -eu
if [[ $2 == install ]]; then
    grep -qx "NETSOR_OWNER_ID=123" .env
    grep -qx "NETSOR_BOT_TOKEN=456:synthetic" .env
    [[ $(stat -c %a .env) == 600 ]]
else
    test ! -e .env
fi
echo "$@" > "$TEST_ROOT/result"
""")
        (scripts / "install-tools.sh").write_text('echo "$@" > "$TEST_ROOT/tools"\n')
        self.pack()

    def pack(self):
        with tarfile.open(
            self.root / "source.tar.gz", "w:gz", pax_headers={"comment": "a" * 64}
        ) as archive:
            archive.add(self.source, arcname="netsor-main")

    def launch(self, mode, success=True):
        result = subprocess.run(
            ["script", "-qec", f"cat launch | bash -s -- {mode}", "/dev/null"],
            input="123\n456:synthetic\n",
            env=self.env,
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertFalse((self.root / "git-called").exists())
        self.assertFalse(list(self.root.glob(".netsor-build.*")))

    def test_enable_updates(self):
        (self.root / "mode").write_text("docker")
        self.launch("enable-updates")
        self.assertEqual((self.root / "tools").read_text().strip(), "--daily")
        self.assertEqual(
            (self.root / "systemctl.log").read_text().strip(),
            "start netsor-update.service",
        )
        self.assertFalse((self.root / "result").exists())

    def test_pipe(self):
        for mode in ("native", "docker"):
            self.launch(mode)
            self.assertTrue(
                (self.root / "result")
                .read_text()
                .startswith(f"{mode} install 1.0-aaaaaaaaaaaa-")
            )
            (self.root / "mode").write_text(mode)
            self.launch("update")
            self.assertTrue(
                (self.root / "result")
                .read_text()
                .startswith(f"{mode} stage 1.0-aaaaaaaaaaaa-")
            )

    def test_rejects_unsafe_or_incomplete_sources(self):
        (self.source / "link").symlink_to("/tmp")
        self.pack()
        self.launch("docker", False)
        (self.root / "source.tar.gz").write_bytes(b"truncated")
        self.launch("native", False)
        self.assertFalse((self.root / "result").exists())
