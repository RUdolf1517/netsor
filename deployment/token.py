#!/usr/bin/python3 -I
"""Install a BotFather replacement in a private terminal, keeping the bot ID."""

import fcntl
import getpass
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def validate(old, token):
    if not re.fullmatch(r"[1-9][0-9]*:[A-Za-z0-9_-]{30,}", token):
        raise ValueError("Invalid token format")
    if old == token or old.split(":")[0] != token.split(":")[0]:
        raise ValueError("Expected a replacement for the same bot")
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=15)
    try:
        conn.request("POST", "/bot" + token + "/getMe")
        result = json.loads(conn.getresponse().read(65536))
        if not result.get("ok") or str(result["result"]["id"]) != old.split(":")[0]:
            raise ValueError("Telegram did not confirm the bot identity")
    finally:
        conn.close()


def replace(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(tmp).unlink(missing_ok=True)


def rotate():
    if os.getuid() or not sys.stdin.isatty():
        raise SystemExit("Run as root from a private terminal")
    path = Path("/etc/netsor/bot.env")
    pattern = re.compile(r"^NETSOR_BOT_TOKEN=(.+)$", re.M)
    text = path.read_text()
    (old,) = pattern.findall(text)
    token = getpass.getpass("New BotFather token (hidden): ").strip()
    validate(old, token)
    state = Path("/var/lib/netsor-control")
    mode = (state / "mode").read_text().strip()
    if mode not in ("native", "docker"):
        raise ValueError("Invalid host mode")
    replace(path, pattern.sub(lambda _: "NETSOR_BOT_TOKEN=" + token, text))
    print("New token installed. Restarting the bot.")
    if mode == "docker":
        subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                "compose.env",
                "up",
                "-d",
                "--no-deps",
                "--force-recreate",
                "--pull",
                "never",
                "bot",
            ],
            cwd="/opt/netsor/current",
            check=True,
        )
    else:
        subprocess.run(["systemctl", "restart", "netsor-bot.service"], check=True)


if __name__ == "__main__":
    with open("/run/netsor-maintenance.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rotate()
        except Exception:
            raise SystemExit(
                "Token change failed. Inspect the bot service and retry."
            ) from None
