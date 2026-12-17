#!/usr/bin/python3 -I
"""Root-only host utility. Stage the tested main revision, never activate it."""

import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

STATE = Path("/var/lib/netsor-control")
REPO = "RUdolf1517/netsor"


def github(path, output=None):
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


def stage():
    rev = github("commits/main")["sha"]
    current = (STATE / "current").read_text().strip()
    if (STATE / "staged").read_text().strip() or f"-{rev[:12]}-" in current:
        return
    run = verified_run(
        rev,
        github("actions/workflows/ci.yml/runs?branch=main&event=push&per_page=10")[
            "workflow_runs"
        ],
    )
    if run is None:
        print("Waiting for successful main CI")
        return
    mode = (STATE / "mode").read_text().strip()
    if mode not in ("docker", "native"):
        raise ValueError("Invalid installation mode")
    if shutil.disk_usage("/var/lib").free < 2 * 1024**3:
        raise OSError("Insufficient staging space")
    with tempfile.TemporaryDirectory(dir="/var/lib") as work:
        root = Path(work)
        repo = source(root, rev)
        if mode == "docker":
            docker(root, rev, run)
        if github("commits/main")["sha"] != rev:
            raise ValueError("main changed during staging")
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        if mode == "docker":
            version = re.search(
                r'^version = "([a-zA-Z0-9._-]+)"',
                (repo / "Cargo.toml").read_text(),
                re.M,
            )[1]
            release = f"{version}-{rev[:12]}-{run}"
            subprocess.run(
                ["docker", "tag", "netsor:ci-" + rev, "netsor:" + release], check=True
            )
            command = ["bash", "scripts/install.sh", mode, "stage", release]
        else:
            env.update(NETSOR_ARCHIVE_REVISION=rev, CARGO_BUILD_JOBS="1")
            for script in (repo / "scripts").glob("*.sh"):
                script.chmod(0o700)
            command = ["bash", "scripts/vps.sh", mode, "stage"]
        subprocess.run(command, cwd=repo, env=env, check=True)


if __name__ == "__main__":
    if os.getuid() != 0:
        raise SystemExit("Run as root")
    with open("/run/netsor-stage.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage()
