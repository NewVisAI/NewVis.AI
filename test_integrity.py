"""Hash-chained audit log and alert-evidence fingerprints detect tampering."""

import importlib
import os
import sqlite3
import tempfile
import unittest


class _TempDB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["SENTINEL_DB_PATH"] = os.path.join(self.tmp, "test.db")
        os.environ.pop("DATABASE_URL", None)
        import db_schema
        importlib.reload(db_schema)
        self.db_path = db_schema.get_db_path()

    def raw(self, sql, params=()):
        conn = sqlite3.connect(self.db_path)
        conn.execute(sql, params)
        conn.commit()
        conn.close()


class AuditChainTest(_TempDB):
    def setUp(self):
        super().setUp()
        import audit_log
        self.audit = importlib.reload(audit_log)
        self.audit.init_audit_db()

    def _write(self, n=4):
        for i in range(n):
            self.audit.record_audit("alice", "principal", "view_snapshot", target=f"alert {i}", ip="10.0.0.1")

    def test_intact_chain_verifies(self):
        self._write()
        r = self.audit.verify_audit_chain()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["entries_checked"], 4)
        self.assertEqual(r["head_hash"], self.audit.get_chain_head())

    def test_edited_row_detected(self):
        self._write()
        self.raw("UPDATE audit_log SET username = 'mallory' WHERE id = 2")
        r = self.audit.verify_audit_chain()
        self.assertFalse(r["ok"])
        self.assertEqual(r["broken_at_id"], 2)
        self.assertIn("altered", r["reason"])

    def test_deleted_row_detected(self):
        self._write()
        self.raw("DELETE FROM audit_log WHERE id = 2")
        r = self.audit.verify_audit_chain()
        self.assertFalse(r["ok"])
        self.assertEqual(r["broken_at_id"], 3)

    def test_unhashed_insert_detected(self):
        self._write(2)
        self.raw("INSERT INTO audit_log (timestamp, username, role, action) VALUES ('x', 'mallory', '-', 'login')")
        self.assertFalse(self.audit.verify_audit_chain()["ok"])

    def test_legacy_rows_and_purge(self):
        # Rows written before the chain existed are reported, not treated as tampering.
        self.raw("INSERT INTO audit_log (timestamp, username, role, action) VALUES ('old', 'bob', '-', 'login')")
        self._write(2)
        r = self.audit.verify_audit_chain()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["legacy_unchained"], 1)
        # The developer purge restarts the chain; the 'clear_audit' entry is its first link.
        self.audit.clear_audit_log()
        self.audit.record_audit("dev", "developer", "clear_audit", details="purged 3 entries")
        r = self.audit.verify_audit_chain()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["entries_checked"], 1)


class EvidenceIntegrityTest(_TempDB):
    def test_verify_file(self):
        from evidence_integrity import sha256_file, verify_file
        path = os.path.join(self.tmp, "alert_1.jpg")
        with open(path, "wb") as fh:
            fh.write(b"\xff\xd8 snapshot bytes")
        digest = sha256_file(path)
        self.assertEqual(verify_file(path, digest)["status"], "verified")
        self.assertEqual(verify_file(path, None)["status"], "not_fingerprinted")
        self.assertEqual(verify_file(None, None)["status"], "absent")
        with open(path, "ab") as fh:
            fh.write(b"edited")
        self.assertEqual(verify_file(path, digest)["status"], "altered")
        os.remove(path)
        self.assertEqual(verify_file(path, digest)["status"], "missing")

    def test_alert_snapshot_fingerprinted_and_verified(self):
        import numpy as np
        import alerts
        alerts = importlib.reload(alerts)
        alerts.SNAPSHOT_DIR = os.path.join(self.tmp, "alert_snapshots")
        alerts.init_alerts_db()
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        # video_path set to an on-disk file = offline reprocess: no notification, no clip recorder thread.
        video = os.path.join(self.tmp, "upload.mp4")
        open(video, "wb").close()
        aid = alerts.record_alert({"alert_type": alerts.FALL_DETECTED, "camera_id": 1, "object_type": "person",
                                   "message": "test", "video_path": video, "frame_number": 10},
                                  frame=frame, bbox=(10, 10, 50, 80))
        r = alerts.verify_alert_evidence(aid)
        self.assertEqual(r["snapshot"]["status"], "verified")
        self.assertEqual(r["clip"]["status"], "not_fingerprinted")  # the user's upload is not ours to hash
        self.assertEqual(r["overall"], "verified")
        with open(alerts.get_alert_by_id(aid)["snapshot_path"], "ab") as fh:
            fh.write(b"tamper")
        self.assertEqual(alerts.verify_alert_evidence(aid)["overall"], "altered")
        self.assertIsNone(alerts.verify_alert_evidence(99999))


if __name__ == "__main__":
    unittest.main()
