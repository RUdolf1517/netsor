"""GitHub only. Verify encrypted uploads and restore against an isolated S3 server."""

import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import boto3

from deployment.s3 import upload


def run(root):
    endpoint = "http://127.0.0.1:5000"
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name="us-east-1",
        aws_access_key_id="fixture",
        aws_secret_access_key="fixture",
    )
    client.create_bucket(Bucket="archive")
    config = root / "rclone.conf"
    password = subprocess.check_output(
        ["rclone", "obscure", secrets.token_hex(32)], text=True
    ).strip()
    config.write_text(f"""[store]
type = s3
provider = Other
endpoint = {endpoint}
access_key_id = fixture
secret_access_key = fixture
region = us-east-1
force_path_style = true

[vault]
type = crypt
remote = store:archive/netsor
password = {password}
""")
    folder = root / "snapshot-20261217T123456123456-abc12345"
    folder.mkdir()
    files = ("archive.db", "manifest.enc")
    for name in files:
        (folder / name).write_bytes(os.urandom(65536))
    upload(root, config)
    upload(root, config)
    objects = client.list_objects_v2(Bucket="archive")["Contents"]
    assert len(objects) == 2
    for item in objects:
        assert all(name not in item["Key"] for name in files)
        data = client.get_object(Bucket="archive", Key=item["Key"])["Body"].read()
        assert data.startswith(b"RCLONE")
    subprocess.run(
        [
            "rclone",
            "--config",
            config,
            "copy",
            "vault:" + folder.name,
            root / "restored",
        ],
        check=True,
    )
    for name in files:
        assert (root / "restored" / name).read_bytes() == (folder / name).read_bytes()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
