#!/usr/bin/python3 -I
"""Root-only host utility. Stage verified main revisions and optionally activate on the host timer."""

import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

STATE = Path("/var/lib/netsor-control")
REPO = "RUdolf1517/netsor"


def github(path, output=None):
    if not os.getenv("GH_TOKEN") and not os.getenv("GITHUB_TOKEN") and output is None:
        return json.loads(
            subprocess.check_output(
                [
                    "curl",
                    "-q",
                    "--proto",
                    "=https",
                    "-fsS",
                    "--max-time",
                    "60",
                    f"https://api.github.com/repos/{REPO}/{path}",
                ],
                timeout=65,
            )
        )
    cmd = ["gh", "api", "--hostname", "github.com", f"repos/{REPO}/{path}"]
    if output is not None:
        subprocess.run(cmd, stdout=output, check=True, timeout=600)
        return
    return json.loads(subprocess.check_output(cmd, timeout=60))


def verified_run(rev, runs):
    if not re.fullmatch("[a-f0-9]{64}", rev):
        raise ValueError("Invalid commit")
    for run in runs:
        if (
            run["head_sha"] == rev
            and run["head_branch"] == "main"
            and run["event"] == "push"
            and run["path"] == ".github/workflows/ci.yml"
            and run["head_repository"]["full_name"].lower() == REPO.lower()
        ):
            return int(run["id"]) if run["conclusion"] == "success" else None
    return None


def source(root, rev):
    path = root / "source.tar.gz"
    subprocess.run(
        [
            "curl",
            "-q",
            "--proto",
            "=https",
            "-fsSL",
            "--max-time",
            "180",
            f"https://codeload.github.com/{REPO}/tar.gz/{rev}",
            "-o",
            path,
        ],
        check=True,
    )
    name = f"netsor-{rev}"
    with tarfile.open(path, "r:gz") as archive:
        if archive.pax_headers.get("comment") != rev:
            raise ValueError("Source revision mismatch")
        for item in archive:
            parts = PurePosixPath(item.name).parts
            if (
                not parts
                or parts[0] != name
                or ".." in parts
                or ".env" in parts
                or not (item.isfile() or item.isdir())
            ):
                raise ValueError("Unexpected archive member")
            archive.extract(item, root, set_attrs=False)
    return root / name


def verified_image(path, digest):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    if "sha256:" + h.hexdigest() != digest:
        raise ValueError("GitHub artifact checksum mismatch")


def docker(root, rev, run):
    if platform.machine() not in ("x86_64", "amd64"):
        raise ValueError("Automatic Docker staging requires Linux amd64")
    rows = github(f"actions/runs/{run}/artifacts")["artifacts"]
    (artifact,) = [
        a for a in rows if a["name"] == f"netsor-linux-amd64-{rev}" and not a["expired"]
    ]
    path = root / "artifact.zip"
    with path.open("wb") as stream:
        github(f"actions/artifacts/{int(artifact['id'])}/zip", stream)
    verified_image(path, artifact["digest"])
    with zipfile.ZipFile(path) as archive:
        if archive.namelist() != ["netsor.tar.gz"]:
            raise ValueError("Unexpected artifact")
        with archive.open("netsor.tar.gz") as inp, (root / "image").open("wb") as out:
            shutil.copyfileobj(inp, out)
    subprocess.run(["docker", "load", "--input", root / "image"], check=True)


def publish(status):
    tmp = STATE / ".check-status"
    tmp.write_text(status + "\n")
    tmp.chmod(0o644)
    tmp.replace(STATE / "check-status")


def activate(release, rev):
    if github("commits/main")["sha"] != rev:
        return "changed"
    publish("installing")
    subprocess.run(["/usr/local/sbin/netsorctl", "auto", release, rev], check=True)
    return "updated"


def stage(auto=False):
    rev = github("commits/main")["sha"]
    current = (STATE / "current").read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}", rev):
        raise ValueError("Invalid commit")
    staged = (STATE / "staged").read_text().strip()
    if f"-{rev[:12]}-" in current:
        return "current"
    if staged:
        verified = STATE / "verified"
        if not verified.exists() or not verified.read_text().startswith(staged + " "):
            return "manual"
    run = verified_run(
        rev,
        github("actions/workflows/ci.yml/runs?branch=main&event=push&per_page=10")[
            "workflow_runs"
        ],
    )
    if run is None:
        return "waiting"
    if staged and verified.read_text().strip() == f"{staged} {rev}":
        return activate(staged, rev) if auto else "ready"
    mode = (STATE / "mode").read_text().strip()
    if mode not in ("docker", "native"):
        raise ValueError("Invalid installation mode")
    if shutil.disk_usage("/var/lib").free < 2 * 1024**3:
        raise OSError("Insufficient staging space")
    with tempfile.TemporaryDirectory(dir="/var/lib") as work:
        root = Path(work)
        repo = source(root, rev)
        artifact = mode == "docker" and bool(
            os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")
        )
        if artifact:
            docker(root, rev, run)
        if github("commits/main")["sha"] != rev:
            raise ValueError("main changed during staging")
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        env.update(
            NETSOR_VERIFIED_REV=rev,
            NETSOR_EXPECT_CURRENT=current,
            NETSOR_EXPECT_STAGED=staged,
        )
        if artifact:
            version = re.search(
                r'^version = "([a-zA-Z0-9._-]+)"',
                (repo / "Cargo.toml").read_text(),
                re.M,
            )[1]
            release = f"{version}-{rev[:12]}-{run}"
            # Tag under the installer's maintenance lock after checking the active release.
            command = ["bash", "scripts/install.sh", mode, "stage", release, rev]
        else:
            env.update(NETSOR_ARCHIVE_REVISION=rev, CARGO_BUILD_JOBS="1")
            for script in (repo / "scripts").glob("*.sh"):
                script.chmod(0o700)
            command = ["bash", "scripts/vps.sh", mode, "stage"]
        subprocess.run(command, cwd=repo, env=env, check=True)

    release = (STATE / "staged").read_text().strip()
    if not release or (STATE / "verified").read_text().strip() != f"{release} {rev}":
        raise RuntimeError("Prepared release changed")
    return activate(release, rev) if auto else "ready"


def check(auto=False):
    publish("checking")
    if not auto:
        try:
            (STATE / "inbox" / "check").rmdir()
        except FileNotFoundError:
            pass
    try:
        status = stage(auto)
        publish("current-auto" if auto and status == "current" else status)
    except Exception:
        publish("failed")
        raise


if __name__ == "__main__":
    if os.getuid() != 0 or sys.argv[1:] not in ([], ["--auto"]):
        raise SystemExit("Run as root: netsor-stage [--auto]")
    with open("/run/netsor-stage.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        check(sys.argv[1:] == ["--auto"])
