import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp()
os.environ["SENTINEL_DB_PATH"] = os.path.join(_TMP, "auth_test.db")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))

import auth  # noqa: E402
from db_schema import connect_db  # noqa: E402


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Own DB regardless of test order (db_schema.DB_PATH is fixed at first import).
        import db_schema
        cls._old_db = db_schema.DB_PATH
        db_schema.DB_PATH = db_schema.Path(os.path.join(_TMP, "auth_test.db"))
        auth.init_users_db()

    @classmethod
    def tearDownClass(cls):
        import db_schema
        db_schema.DB_PATH = cls._old_db

    def setUp(self):
        auth._failed_attempts.clear()

    def test_lockout_after_max_attempts(self):
        for i in range(auth.MAX_ATTEMPTS):
            self.assertIsNone(auth.authenticate("principal", f"wrong{i}"))
        # Correct password is refused while locked out.
        self.assertIsNone(auth.authenticate("principal", "principal@sentinel"))

    def test_success_before_limit_clears_counter(self):
        auth.authenticate("techteam", "bad")
        self.assertIsNotNone(auth.authenticate("techteam", "tech@sentinel"))
        self.assertNotIn("techteam", auth._failed_attempts)

    def test_tokens_stored_hashed(self):
        token = auth.create_token("developer", "developer")
        with connect_db(validate_schema=False) as conn:
            rows = [r[0] for r in conn.execute("SELECT token FROM active_tokens")]
        self.assertNotIn(token, rows)
        self.assertIn(auth._token_key(token), rows)
        self.assertEqual(auth._resolve_token(token)["username"], "developer")
        auth.revoke_token(token)
        self.assertIsNone(auth._resolve_token(token))

    def test_password_change_revokes_sessions(self):
        token = auth.create_token("techteam", "tech")
        auth.upsert_user("techteam", "new-pass-123", "tech")
        self.assertIsNone(auth._resolve_token(token))
        auth.upsert_user("techteam", "tech@sentinel", "tech")

    def test_production_refuses_default_passwords(self):
        os.environ["SENTINEL_PRODUCTION"] = "1"
        import db_schema
        old = db_schema.DB_PATH
        try:
            db_schema.DB_PATH = db_schema.Path(os.path.join(_TMP, "fresh.db"))
            with self.assertRaises(RuntimeError):
                auth.init_users_db()
        finally:
            os.environ.pop("SENTINEL_PRODUCTION")
            db_schema.DB_PATH = old


if __name__ == "__main__":
    unittest.main()
