import json
import sqlite3
import unittest
from pathlib import Path

from bot.i18n import language
from bot.panels import coverage, dialog_stats


class DialogStats(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        for migration in sorted(Path("migrations").glob("*.sql")):
            self.db.executescript(migration.read_text())
        self.db.execute(
            "INSERT INTO settings(id,retention_days,markdown_threshold) VALUES(1,30,100)"
        )
        self.db.execute("INSERT INTO sources(chat,active,days) VALUES(2,1,7)")
        self.sql = Path("src/dialog_stats.sql").read_text()

    def add(self, mid, rev, author=2, missing=0, chat=2, origin="a", dialog=1):
        self.db.execute(
            """INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,dialog,
               media,missing_media,bundle_bytes) VALUES(?,?,?,?,?,?,X'00',?,?,?,?)""",
            (
                f"{chat}-{origin}-{mid}-{rev}",
                chat,
                mid,
                author,
                rev,
                origin,
                dialog,
                int(bool(rev) and missing == 0),
                missing,
                123 if missing is not None else None,
            ),
        )

    def rows(self, chat=2, offset=0):
        return [json.loads(row[2]) for row in self.db.execute(self.sql, (chat, offset))]

    def test_versions_scope_gaps_and_expiry(self):
        self.add(1, 0)
        self.add(1, 1)
        self.add(2, 0, author=1, missing=1)
        self.add(1, 0, origin="b")
        self.add(3, 0, dialog=0)
        self.add(4, 0, chat=3)
        self.db.execute("UPDATE entries SET missing_edit=3 WHERE revision=1")
        self.db.execute("UPDATE entries SET deleted_at=unixepoch() WHERE origin='b'")
        (row,) = self.rows()
        self.assertEqual(
            (row["count"], row["messages"], row["incoming"], row["deleted"]),
            (4, 3, 2, 1),
        )
        self.assertEqual(
            (row["bytes"], row["media"], row["missing_files"], row["missing_edits"]),
            (492, 1, 1, 1),
        )
        self.assertEqual(coverage(row)[0], "🟠")
        self.assertEqual(len(self.rows(0)), 2)
        self.assertEqual(len(self.rows(0, 1)), 1)
        self.db.execute("UPDATE entries SET created=unixepoch()-8*86400")
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.rows(0)), 1)

    def test_legacy_and_pause(self):
        self.add(1, 0)
        self.assertEqual(coverage(self.rows()[0])[0], "🟢")
        self.add(2, 0, missing=None)
        self.db.execute("UPDATE sources SET active=0")
        (row,) = self.rows()
        self.assertEqual(coverage(row)[0], "⚪")
        for lang, word in (("ru", "приостановлена"), ("en", "paused")):
            token = language.set(lang)
            try:
                text = dialog_stats(
                    row, {"dialog": True}, {"enabled": True, "connected": True}
                )
                self.assertIn(word, text)
                self.assertIn("1/2", text)
            finally:
                language.reset(token)
