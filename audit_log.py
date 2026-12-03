"""
Basic audit trail — who viewed/did what, and when.

Every sensitive action in the backend (login, running a search, viewing an
alert snapshot, opening a clip, watching a live camera, generating a report,
changing zones/users) is recorded here with the acting user, their role, the
action, the target, and a timestamp. Stored in the shared events database so
it works on both SQLite and PostgreSQL.

The trail is append-only for everyone except the developer role: principal and
tech can view it but cannot delete, and the only purge path is a developer-only
DELETE /api/audit (clear_audit_log below), which itself records who cleared it.

Tamper evidence (hash chain)
----------------------------
Each entry stores the SHA-256 of the previous entry (prev_hash) and of its own canonical content
(entry_hash). Editing, deleting or inserting any row in the middle breaks the chain, and
verify_audit_chain() reports the first broken row. Exposed as GET /api/audit/verify.

Limits, stated plainly:
  * Someone with raw write access to the DB can rewrite the *whole* chain consistently. To catch
    that, anchor the head hash (get_chain_head()) somewhere they can't reach, e.g. the daily report.
  * The chain lock is per-process. Run uvicorn with a single worker (the current setup), or the
    chain can fork under concurrent writers.
  * Rows written before this feature have no hashes; they are reported as legacy_unchained.
  * The developer-only purge restarts the chain from genesis; its own 'clear_audit' entry is the
    first link of the new chain.
"""

import hashlib
import json
import threading
from datetime import datetime
from typing import Dict, List, Optional

from db_schema import _ensure_column, adapt_query, connect_db, get_db_type

GENESIS = "0" * 64
_CHAIN_LOCK = threading.Lock()
_FIELDS = ("timestamp", "username", "role", "action", "target", "details", "ip")


def _entry_hash(row: Dict, prev_hash: str) -> str:
    payload = {k: row.get(k) for k in _FIELDS}
    payload["prev_hash"] = prev_hash
    blob = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _last_hash(cursor) -> str:
    cursor.execute("SELECT entry_hash FROM audit_log WHERE entry_hash IS NOT NULL ORDER BY id DESC LIMIT 1")
    row = cursor.fetchone()
    return row[0] if row else GENESIS


def init_audit_db() -> None:
    conn = connect_db(validate_schema=False)
    cursor = conn.cursor()
    pk = (
        "id SERIAL PRIMARY KEY"
        if get_db_type() == "postgres"
        else "id INTEGER PRIMARY KEY AUTOINCREMENT"
    )
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS audit_log (
            {pk},
            timestamp TEXT,
            username TEXT,
            role TEXT,
            action TEXT,
            target TEXT,
            details TEXT,
            ip TEXT
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_log (timestamp)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log (username)")
    _ensure_column(cursor, "audit_log", "prev_hash", "TEXT")
    _ensure_column(cursor, "audit_log", "entry_hash", "TEXT")
    conn.commit()
    conn.close()


def record_audit(
    username: Optional[str],
    role: Optional[str],
    action: str,
    target: Optional[str] = None,
    details: Optional[str] = None,
    ip: Optional[str] = None,
) -> None:
    """Append one hash-chained entry. Never raises into the request path."""
    try:
        row = {
            "timestamp": datetime.now().replace(microsecond=0).isoformat(),
            "username": username or "-",
            "role": role or "-",
            "action": action,
            "target": target,
            "details": details,
            "ip": ip,
        }
        with _CHAIN_LOCK:
            conn = connect_db(validate_schema=False)
            try:
                cursor = conn.cursor()
                prev = _last_hash(cursor)
                cursor.execute(
                    adapt_query(
                        """
                        INSERT INTO audit_log
                        (timestamp, username, role, action, target, details, ip, prev_hash, entry_hash)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """
                    ),
                    tuple(row[k] for k in _FIELDS) + (prev, _entry_hash(row, prev)),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:  # auditing must never break the action it records
        print(f"[AUDIT] failed to record '{action}': {exc}")


def verify_audit_chain() -> Dict:
    """Walk the trail in id order and recompute every hash.

    Returns {"ok": bool, "entries_checked", "legacy_unchained", "head_hash", and on failure
    "broken_at_id" + "reason"}.
    """
    conn = connect_db(validate_schema=False)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, timestamp, username, role, action, target, details, ip, prev_hash, entry_hash "
            "FROM audit_log ORDER BY id"
        )
        rows = cursor.fetchall()
    finally:
        conn.close()

    prev = GENESIS
    checked = legacy = 0
    chain_started = False
    for r in rows:
        row = dict(zip(("id",) + _FIELDS + ("prev_hash", "entry_hash"), r))
        if row["entry_hash"] is None:
            if chain_started:
                return {"ok": False, "entries_checked": checked, "legacy_unchained": legacy,
                        "broken_at_id": row["id"], "reason": "unhashed row inserted after the chain began"}
            legacy += 1
            continue
        chain_started = True
        checked += 1
        if row["prev_hash"] != prev:
            return {"ok": False, "entries_checked": checked, "legacy_unchained": legacy,
                    "broken_at_id": row["id"], "reason": "prev_hash mismatch (a row was deleted or reordered)"}
        if _entry_hash(row, prev) != row["entry_hash"]:
            return {"ok": False, "entries_checked": checked, "legacy_unchained": legacy,
                    "broken_at_id": row["id"], "reason": "entry content altered"}
        prev = row["entry_hash"]
    return {"ok": True, "entries_checked": checked, "legacy_unchained": legacy, "head_hash": prev}


def get_chain_head() -> str:
    """Hash of the newest entry: anchor it outside the DB to detect a full-chain rewrite."""
    conn = connect_db(validate_schema=False)
    try:
        return _last_hash(conn.cursor())
    finally:
        conn.close()


def clear_audit_log() -> int:
    """Purge every audit entry and return how many rows were removed.

    Developer-only (exposed via DELETE /api/audit). The caller is expected to
    record a 'clear_audit' entry *after* calling this, so the freshly emptied
    trail still shows who performed the purge.
    """
    with _CHAIN_LOCK:
        conn = connect_db(validate_schema=False)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM audit_log")
        removed = cursor.fetchone()[0]
        cursor.execute("DELETE FROM audit_log")
        conn.commit()
        conn.close()
    return removed


def get_audit_log(
    username: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 200,
) -> List[Dict]:
    conn = connect_db(validate_schema=False)
    cursor = conn.cursor()
    sql = "SELECT id, timestamp, username, role, action, target, details, ip FROM audit_log WHERE 1=1"
    params: List[object] = []
    if username:
        sql += " AND username = ?"
        params.append(username)
    if action:
        sql += " AND action = ?"
        params.append(action)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    cursor.execute(adapt_query(sql), params)
    rows = cursor.fetchall()
    conn.close()
    return [
        {
            "id": r[0],
            "timestamp": r[1],
            "username": r[2],
            "role": r[3],
            "action": r[4],
            "target": r[5],
            "details": r[6],
            "ip": r[7],
        }
        for r in rows
    ]
