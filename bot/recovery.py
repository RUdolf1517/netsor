"""Offline verified snapshots and local export. No Telegram credentials required."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

CODEC = "f666d2b46e13423077bd0984588ebbc6ca177dff"


def engine(action, data, *args, output=subprocess.PIPE):
    return subprocess.run(
        [os.getenv("NETSOR_ENGINE", "netsor-engine"), "recovery", action, *args],
        input=data,
        stdout=output,
        check=True,
    ).stdout


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def manifest(folder):
    data = engine("manifest", (folder / "manifest.enc").read_bytes())
    info = json.loads(data)
    if info["version"] != 1 or info["owner"] != int(os.environ["NETSOR_OWNER_ID"]):
        raise ValueError("incompatible manifest")
    return info


def verify(folder):
    info = manifest(folder)
    path = folder / "archive.db"
    if digest(path) != info["sha256"]:
        raise ValueError("snapshot digest mismatch")
    with readonly(path) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("invalid SQLite snapshot")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("broken references")
    return info


def backup_space(root, extra):
    reserve = int(os.getenv("NETSOR_MIN_FREE_MIB", "64")) * 1048576
    quota = int(os.getenv("NETSOR_BACKUP_QUOTA_MIB", "0")) * 1048576
    if min(reserve, quota) < 0:
        raise ValueError("invalid backup budget")
    if shutil.disk_usage(root).free < reserve + extra:
        raise OSError("backup free space reserve")
    if quota:
        used = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        if used + extra > quota:
            raise OSError("backup quota exceeded")


def mark_verified():
    marker = os.getenv("NETSOR_BACKUP_MARKER")
    if marker:
        path = Path(marker)
        if path.name != "netsor-verified.timestamp":
            raise ValueError("unexpected marker name")
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            stamp = Path(tmp) / path.name
            stamp.write_text(str(int(time.time())))
            stamp.replace(path)


def backup(source, root, keep):
    if keep < 1:
        raise ValueError("keep must be positive")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise ValueError("backup directory must be private")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    final = root / f"snapshot-{stamp}-{secrets.token_hex(4)}"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        path = folder / "archive.db"
        with readonly(source) as src, closing(sqlite3.connect(path)) as db:
            pages = src.execute("PRAGMA page_count").fetchone()[0]
            block = src.execute("PRAGMA page_size").fetchone()[0]
            backup_space(root, pages * block + 1048576)

            def monitor(status, remaining, total):
                if remaining % 4096 < 128:
                    backup_space(root, remaining * block)

            src.backup(db, pages=128, progress=monitor)
            db.execute("PRAGMA journal_mode=DELETE").fetchone()
            owner, verifier = db.execute("SELECT owner,verifier FROM config").fetchone()
            records = {}
            modern = "codec" in {r[1] for r in db.execute("PRAGMA table_info(entries)")}
            sql = (
                "SELECT id,wrapped,codec,format,ecc,compressed FROM entries WHERE pending IS NULL"
                if modern
                else "SELECT id,wrapped,NULL,2,0,0 FROM entries WHERE pending IS NULL"
            )
            for key, wrapped, codec, version, ecc, compressed in db.execute(sql):
                if not re.fullmatch("[0-9a-f]{24}", key):
                    raise ValueError("invalid entry ID")
                hashes = []
                compact = []
                for n, pgn in db.execute(
                    "SELECT n,pgn FROM parts WHERE entry=? ORDER BY n", (key,)
                ):
                    if n != len(hashes):
                        raise ValueError(f"{key} missing part {len(hashes) + 1}")
                    hashes.append(hashlib.sha256(pgn).hexdigest())
                    compact.append(pgn.startswith(b"NSV2\x00"))
                if not hashes:
                    raise ValueError(f"{key} has no parts")
                records[key] = dict(
                    id=key,
                    wrapped=wrapped.hex(),
                    count=len(hashes),
                    hashes=hashes,
                    compact=compact,
                    codec=codec or CODEC,
                    format=version,
                    ecc=ecc,
                    compressed=bool(compressed),
                )
        body = dict(
            version=1, owner=owner, codec=CODEC, records=records, sha256=digest(path)
        )
        sealed = engine("seal", json.dumps(body).encode(), verifier.hex())
        backup_space(root, len(sealed))
        (folder / "manifest.enc").write_bytes(sealed)
        verify(folder)
        for file in (path, folder / "manifest.enc"):
            with file.open("rb") as f:
                os.fsync(f.fileno())
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        folder.rename(final)
    fd = os.open(root, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    mark_verified()
    owned = []
    for old in root.glob("snapshot-*"):
        if old.is_symlink() or not re.fullmatch(
            r"snapshot-\d{8}T\d{12}-[a-f0-9]{8}", old.name
        ):
            continue
        if not (old / "manifest.enc").is_file():
            continue
        try:
            manifest(old)
        except (ValueError, subprocess.CalledProcessError):
            continue
        owned.append(old)
    for old in sorted(owned, reverse=True)[keep:]:
        if old != final:
            shutil.rmtree(old)
    return final


def restore(folder, key, output, parts=None):
    info = manifest(folder) if parts else verify(folder)
    record = info["records"][key]
    if record.get("format", 2) != 2 or record.get("codec", info["codec"]) != CODEC:
        raise ValueError("use the saved codec release")
    with tempfile.TemporaryDirectory() as tmp:
        directory = parts or Path(tmp)
        if not parts:
            with readonly(folder / "archive.db") as db:
                for n, data in db.execute(
                    "SELECT n,pgn FROM parts WHERE entry=?", (key,)
                ):
                    (directory / f"{key}-{n + 1}.pgn").write_bytes(data)
        for n, expected in enumerate(record["hashes"], 1):
            path = directory / f"{key}-{n}.pgn"
            if not path.is_file():
                raise ValueError(f"missing part {n}")
            if path.stat().st_size >= 49_000_000:
                raise ValueError(f"oversized part {n}")
            if digest(path) != expected:
                if not parts or not record.get("compact") or not record["compact"][n - 1]:
                    raise ValueError(f"corrupt or reordered part {n}")
                try:
                    packed = engine("pack", path.read_bytes())
                except subprocess.CalledProcessError:
                    raise ValueError(f"corrupt or reordered part {n}") from None
                if hashlib.sha256(packed).hexdigest() != expected:
                    raise ValueError(f"corrupt or reordered part {n}")
        with tempfile.NamedTemporaryFile(dir=output.parent) as f:
            engine("decode", json.dumps(record).encode(), directory, output=f)
            os.fsync(f.fileno())
            os.link(f.name, output)


def rotate(folder, destination, new_key):
    """Resume a verified offline key change without mutating the source."""
    info = verify(folder)
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.is_symlink() or destination.stat().st_mode & 0o077:
        raise ValueError("private output directory required")
    if new_key.stat().st_mode & 0o077 or new_key.resolve().is_relative_to(
        destination.resolve()
    ):
        raise ValueError("keep the new key private and separate")
    with (destination / "rotation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        work = destination / "rotation.partial"
        output = destination / "archive.db"
        marker = destination / "source.sha256"
        if output.exists():
            raise FileExistsError(output)
        if work.exists():
            if marker.read_text() != info["sha256"]:
                raise ValueError("wrong source snapshot")
        else:
            marker.write_text(info["sha256"])
            with tempfile.NamedTemporaryFile(dir=destination) as tmp:
                with (folder / "archive.db").open("rb") as src:
                    shutil.copyfileobj(src, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
                if digest(Path(tmp.name)) != info["sha256"]:
                    raise ValueError("source changed")
                os.link(tmp.name, work)
        engine("rotate", b"", work, new_key, info["sha256"])
        verify(folder)
        work.rename(output)
        return output


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    save = commands.add_parser("backup")
    save.add_argument("source", type=Path)
    save.add_argument("--keep", type=int, default=7)
    for command in [
        save,
        commands.add_parser("verify"),
        commands.add_parser("restore"),
    ]:
        command.add_argument("folder", type=Path)
    command.add_argument("entry")
    command.add_argument("output", type=Path)
    command.add_argument("--parts", type=Path)
    rotation = commands.add_parser("rotate")
    rotation.add_argument("folder", type=Path)
    rotation.add_argument("destination", type=Path)
    rotation.add_argument("new_key", type=Path)
    args = parser.parse_args()
    if args.action == "rotate":
        print(rotate(args.folder, args.destination, args.new_key))
    elif args.action == "backup":
        print(backup(args.source, args.folder, args.keep))
    elif args.action == "verify":
        info = verify(args.folder)
        print(
            f"Verified {len(info['records'])} completed records, codec {info['codec']}"
        )
    else:
        restore(args.folder, args.entry, args.output, args.parts)


if __name__ == "__main__":
    main()
