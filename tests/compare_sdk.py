"""GitHub integration comparison with the SDK from the verified source tarball."""

import os
import subprocess
import tempfile
from pathlib import Path


def main():
    from shachofen import Shachofen

    release = Path("target/shachofen/release").resolve()
    sdk = Shachofen(release / "examples/shachofen-bridge", max_concurrent=1)
    data = bytes(range(256)) + "NETSOR • offline recovery 🗝".encode()
    secret = os.urandom(32)
    binary = sdk.seal(secret, data)
    if sdk.open(secret, binary) != data:
        raise RuntimeError("SDK mismatch")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "key").write_bytes(secret)
        (root / "payload").write_bytes(data)
        for action, source, output in (
            ("encode", "payload", "archive.pgn"),
            ("decode", "archive.pgn", "decoded"),
        ):
            subprocess.run(
                [
                    release / "shachofen",
                    action,
                    "--format",
                    "v2",
                    "--key-file",
                    "key",
                    source,
                    output,
                ],
                cwd=root,
                env={"PATH": "/usr/bin:/bin", "TMPDIR": work},
                capture_output=True,
                timeout=60,
                check=True,
            )
        pgn = (root / "archive.pgn").read_bytes()
        if (root / "decoded").read_bytes() != data:
            raise RuntimeError("PGN mismatch")
        try:
            sdk.open(secret, pgn)
        except RuntimeError:
            print(f"SDK binary {len(binary)} bytes, CLI PGN {len(pgn)} bytes")
        else:
            raise RuntimeError("SDK carrier support changed, review the codec contract")


if __name__ == "__main__":
    main()
