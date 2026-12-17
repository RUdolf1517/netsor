import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deployment import s3, token, updates


class Operations(unittest.TestCase):
    def test_release_gate(self):
        rev = "a" * 64
        run = dict(
            id=45,
            head_sha=rev,
            head_branch="main",
            event="push",
            path=".github/workflows/ci.yml",
            head_repository=dict(full_name=updates.REPO),
            conclusion="success",
        )
        self.assertEqual(updates.verified_run(rev, [run]), 45)
        for override in [
            dict(head_sha="b" * 64),
            dict(event="pull_request"),
            dict(head_branch="dev"),
            dict(path="other.yml"),
            dict(head_repository=dict(full_name="fork/netsor")),
            dict(conclusion=None),
            dict(conclusion="failure"),
        ]:
            self.assertIsNone(updates.verified_run(rev, [run | override]))
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "download"
            image.write_bytes(b"synthetic")
            digest = "sha256:" + hashlib.sha256(image.read_bytes()).hexdigest()
            updates.verified_image(image, digest)
            image.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                updates.verified_image(image, digest)

    def test_replacement_identity_and_permissions(self):
        old = "1:" + "a" * 40
        new = "1:" + "b" * 40
        with patch("deployment.token.http.client.HTTPSConnection") as https:
            with self.assertRaises(ValueError):
                token.validate(old, old)
            with self.assertRaises(ValueError):
                token.validate(old, "2:" + "c" * 40)
            https.assert_not_called()
            response = https.return_value.getresponse.return_value
            response.read.return_value = b'{"ok":true,"result":{"id":2}}'
            with self.assertRaises(ValueError):
                token.validate(old, new)
            response.read.return_value = b'{"ok":true,"result":{"id":1}}'
            token.validate(old, new)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bot.env"
            token.replace(path, new)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_text(), new)

    def test_plain_remote_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "s3.conf"
            path.write_text("[store]\ntype=s3\n[vault]\ntype=s3\n")
            with self.assertRaises(ValueError):
                s3.upload(root, path)
