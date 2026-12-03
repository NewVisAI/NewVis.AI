"""SHA-256 fingerprints for alert evidence (snapshots and recorded clips).

When an alert snapshot or clip is written, its SHA-256 is stored on the alert row. Later,
verify_file() recomputes it so a principal can show that the image or clip handed to parents,
police or the board is byte-for-byte the one the system captured at the time.

Ported in spirit from the police-investigation-platform evidence intake (hash on capture, verify on
demand). This proves the file was not changed *after* capture. It does not prove the camera
feed itself was genuine, and a person with write access to both the file and the DB could replace
both; the hash-chained audit log (audit_log.py) records who viewed or cleared evidence.
"""

from __future__ import annotations

import hashlib
import os
from typing import Optional

_CHUNK = 1024 * 1024


def sha256_file(path: str) -> Optional[str]:
    """Hex SHA-256 of a file, or None if it can't be read."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(_CHUNK), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def verify_file(path: Optional[str], expected: Optional[str]) -> dict:
    """Compare a file against its recorded hash.

    status: "verified" | "altered" | "missing" (file gone) | "not_fingerprinted" (no hash stored,
    e.g. evidence captured before this feature) | "absent" (no file was ever recorded).
    """
    if not path:
        return {"status": "absent"}
    if not os.path.exists(path):
        return {"status": "missing", "path": os.path.basename(path), "expected_sha256": expected}
    if not expected:
        return {"status": "not_fingerprinted", "path": os.path.basename(path)}
    actual = sha256_file(path)
    return {
        "status": "verified" if actual == expected else "altered",
        "path": os.path.basename(path),
        "expected_sha256": expected,
        "actual_sha256": actual,
    }
