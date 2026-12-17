#!/usr/bin/python3 -I
"""Upload the newest successful snapshot through a dedicated rclone crypt remote."""

import configparser
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlparse


def upload(root, config):
    parser = configparser.ConfigParser(interpolation=None)
    with config.open() as stream:
        parser.read_file(stream)
    store, vault = parser["store"], parser["vault"]
    endpoint = urlparse(store.get("endpoint", ""))
    if (
        store["type"] != "s3"
        or vault["type"] != "crypt"
        or not re.fullmatch(r"store:[A-Za-z0-9.-]+(/[A-Za-z0-9._-]+)*", vault["remote"])
        or not vault["password"]
        or vault.get("filename_encryption", "standard") != "standard"
        or (
            endpoint.geturl()
            and endpoint.scheme != "https"
            and endpoint.hostname != "127.0.0.1"
        )
    ):
        raise ValueError("Expected an encrypted S3 remote")
    folders = [
        p
        for p in root.glob("snapshot-*")
        if not p.is_symlink()
        and re.fullmatch(r"snapshot-\d{8}T\d{12}-[a-f0-9]{8}", p.name)
    ]
    folder = max(folders, key=lambda p: p.name)
    files = ("archive.db", "manifest.enc")
    if any((folder / f).is_symlink() or not (folder / f).is_file() for f in files):
        raise ValueError("Incomplete backup")
    remote = "vault:" + folder.name
    base = [
        "rclone",
        "--config",
        str(config),
        "--transfers",
        "1",
        "--s3-upload-concurrency",
        "1",
        "--checkers",
        "1",
        "--buffer-size",
        "1M",
        "--retries",
        "3",
        "--log-level",
        "ERROR",
    ]
    for name in files:
        subprocess.run(
            base + ["copyto", str(folder / name), remote + "/" + name, "--immutable"],
            check=True,
        )
    subprocess.run(
        base
        + [
            "check",
            str(folder),
            remote,
            "--download",
            "--include",
            "/archive.db",
            "--include",
            "/manifest.enc",
        ],
        check=True,
    )


if __name__ == "__main__":
    upload(
        Path("/var/backups/netsor-daily"),
        Path(os.environ["CREDENTIALS_DIRECTORY"]) / "rclone.conf",
    )
