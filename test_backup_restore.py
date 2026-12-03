"""Backup → verify → restore round trip, and tampered backups are refused."""

import importlib
import os
import sqlite3
import tempfile
import unittest


class BackupRestoreTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.dest = tempfile.mkdtemp()
        os.environ["SENTINEL_DB_PATH"] = os.path.join(self.root, "cctv_logs.db")
        os.environ.pop("DATABASE_URL", None)
        import db_schema
        importlib.reload(db_schema)
        import audit_log
        importlib.reload(audit_log).init_audit_db()
        audit_log.record_audit("alice", "principal", "login")
        os.makedirs(os.path.join(self.root, "alert_snapshots"))
        with open(os.path.join(self.root, "alert_snapshots", "alert_1.jpg"), "wb") as fh:
            fh.write(b"jpeg-bytes")
        with open(os.path.join(self.root, "zones.json"), "w") as fh:
            fh.write('{"zones": []}')
        import backup_restore
        self.br = importlib.reload(backup_restore)

    def _rows(self):
        c = sqlite3.connect(os.environ["SENTINEL_DB_PATH"])
        n = c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        c.close()
        return n

    def test_round_trip(self):
        out = self.br.backup(self.dest, root=self.root)
        v = self.br.verify(out)
        self.assertTrue(v["ok"], v)
        self.assertIsNotNone(v["audit_chain_head"])
        # damage the live site
        os.remove(os.path.join(self.root, "alert_snapshots", "alert_1.jpg"))
        with open(os.path.join(self.root, "zones.json"), "w") as fh:
            fh.write("broken")
        c = sqlite3.connect(os.environ["SENTINEL_DB_PATH"])
        c.execute("DELETE FROM audit_log")
        c.commit()
        c.close()
        self.assertEqual(self._rows(), 0)

        res = self.br.restore(out, root=self.root)
        self.assertEqual(self._rows(), 1)
        with open(os.path.join(self.root, "alert_snapshots", "alert_1.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"jpeg-bytes")
        with open(os.path.join(self.root, "zones.json")) as fh:
            self.assertEqual(fh.read(), '{"zones": []}')
        self.assertTrue(res["moved_aside"])  # the damaged state was kept, not deleted
        self.assertNotIn("warning", res)

    def test_tampered_backup_refused(self):
        out = self.br.backup(self.dest, root=self.root)
        with open(os.path.join(out, "files", "zones.json"), "a") as fh:
            fh.write("x")
        v = self.br.verify(out)
        self.assertFalse(v["ok"])
        self.assertEqual(v["altered"], ["files/zones.json"])
        with self.assertRaises(RuntimeError):
            self.br.restore(out, root=self.root)


if __name__ == "__main__":
    unittest.main()
