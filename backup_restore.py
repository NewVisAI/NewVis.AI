"""Backup and restore of a NewVis site: database, alert evidence and configuration.

Ported in spirit from the police-investigation-platform's deploy/backup.sh + restore.sh, rewritten
in Python so it runs the same on the native Windows install, WSL and Linux.

    python backup_restore.py backup  D:\\Backups          -> D:\\Backups\\newvis-backup-<UTC stamp>\\
    python backup_restore.py verify  D:\\Backups\\newvis-backup-20261203T210000Z
    python backup_restore.py restore D:\\Backups\\newvis-backup-20261203T210000Z --yes

A backup folder holds:
    db.sqlite3 | db.pgdump   consistent copy of the live DB (SQLite online-backup API, or pg_dump)
    files/...                 alert_snapshots/, alert_clips/ and the site config (cameras.json, zones.json,
                              lines.json, deployment.json, school_calendar.json, license.key)
    MANIFEST.json             SHA-256 + size of every file above, plus the audit-chain head at backup time

Restore refuses to run unless the manifest verifies, and moves the current DB and folders aside to
`*.pre-restore-<stamp>` first, so a restore can itself be undone. Stop the server before restoring.

Not included: models/, uploads, reid_crops/, frames/ (re-creatable or large) and dev_keys/ (secrets
that must never travel with a site backup). Encrypt the backup folder before it leaves the site:
it contains footage snapshots of people.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
EVIDENCE_DIRS = ("alert_snapshots", "alert_clips")
CONFIG_FILES = ("cameras.json", "zones.json", "lines.json", "deployment.json", "school_calendar.json", "license.key")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _db_type() -> str:
    return "postgres" if os.environ.get("DATABASE_URL") else "sqlite"


def _db_path() -> str:
    import db_schema
    return db_schema.get_db_path()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup(dest_root: str, root: str = ROOT) -> str:
    out = os.path.join(dest_root, f"newvis-backup-{_stamp()}")
    os.makedirs(out)
    files: dict = {}

    # 1. database: a consistent snapshot even while the server is writing
    if _db_type() == "sqlite":
        target = os.path.join(out, "db.sqlite3")
        src = sqlite3.connect(_db_path())
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    else:
        target = os.path.join(out, "db.pgdump")
        with open(target, "wb") as fh:
            subprocess.run(["pg_dump", "-Fc", "-d", os.environ["DATABASE_URL"]], stdout=fh, check=True)

    # 2. evidence folders + config
    for d in EVIDENCE_DIRS:
        src_dir = os.path.join(root, d)
        if os.path.isdir(src_dir):
            shutil.copytree(src_dir, os.path.join(out, "files", d))
    for f in CONFIG_FILES:
        if os.path.isfile(os.path.join(root, f)):
            os.makedirs(os.path.join(out, "files"), exist_ok=True)
            shutil.copy2(os.path.join(root, f), os.path.join(out, "files", f))

    # 3. manifest
    for dirpath, _, names in os.walk(out):
        for n in names:
            p = os.path.join(dirpath, n)
            rel = os.path.relpath(p, out).replace(os.sep, "/")
            files[rel] = {"sha256": _sha256(p), "bytes": os.path.getsize(p)}
    try:
        from audit_log import get_chain_head
        head = get_chain_head()
    except Exception:
        head = None
    manifest = {"created_utc": _stamp(), "db_type": _db_type(), "source_root": root,
                "audit_chain_head": head, "files": files}
    with open(os.path.join(out, "MANIFEST.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return out


def verify(backup_dir: str) -> dict:
    """Recompute every hash. ok=False lists what is missing, altered or unexpected."""
    with open(os.path.join(backup_dir, "MANIFEST.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    missing, altered, extra = [], [], []
    for rel, meta in manifest["files"].items():
        p = os.path.join(backup_dir, *rel.split("/"))
        if not os.path.isfile(p):
            missing.append(rel)
        elif _sha256(p) != meta["sha256"]:
            altered.append(rel)
    for dirpath, _, names in os.walk(backup_dir):
        for n in names:
            rel = os.path.relpath(os.path.join(dirpath, n), backup_dir).replace(os.sep, "/")
            if rel != "MANIFEST.json" and rel not in manifest["files"]:
                extra.append(rel)
    return {"ok": not (missing or altered or extra), "files": len(manifest["files"]),
            "missing": missing, "altered": altered, "unexpected": extra,
            "audit_chain_head": manifest.get("audit_chain_head")}


def restore(backup_dir: str, root: str = ROOT) -> dict:
    check = verify(backup_dir)
    if not check["ok"]:
        raise RuntimeError(f"backup failed verification, nothing restored: {check}")
    with open(os.path.join(backup_dir, "MANIFEST.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    stamp = _stamp()
    moved = []

    if manifest["db_type"] == "sqlite":
        if _db_type() != "sqlite":
            raise RuntimeError("backup is SQLite but DATABASE_URL points at PostgreSQL")
        live = _db_path()
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(live + suffix):
                aside = f"{live}{suffix}.pre-restore-{stamp}"
                os.replace(live + suffix, aside)
                moved.append(aside)
        shutil.copy2(os.path.join(backup_dir, "db.sqlite3"), live)
    else:
        subprocess.run(["pg_restore", "--clean", "--if-exists", "-d", os.environ["DATABASE_URL"],
                        os.path.join(backup_dir, "db.pgdump")], check=True)

    files_root = os.path.join(backup_dir, "files")
    for d in EVIDENCE_DIRS:
        src = os.path.join(files_root, d)
        dst = os.path.join(root, d)
        if os.path.isdir(dst):
            aside = f"{dst}.pre-restore-{stamp}"
            os.replace(dst, aside)
            moved.append(aside)
        if os.path.isdir(src):
            shutil.copytree(src, dst)
    for f in CONFIG_FILES:
        src = os.path.join(files_root, f)
        if os.path.isfile(src):
            dst = os.path.join(root, f)
            if os.path.isfile(dst):
                aside = f"{dst}.pre-restore-{stamp}"
                shutil.copy2(dst, aside)
                moved.append(aside)
            shutil.copy2(src, dst)

    result = {"restored_from": backup_dir, "moved_aside": moved}
    if os.path.normcase(os.path.abspath(manifest.get("source_root", root))) != os.path.normcase(os.path.abspath(root)):
        result["warning"] = ("backup came from another install folder; alerts store absolute snapshot/clip "
                             "paths, so those links will not resolve until paths are rewritten")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup").add_argument("dest")
    sub.add_parser("verify").add_argument("backup_dir")
    r = sub.add_parser("restore")
    r.add_argument("backup_dir")
    r.add_argument("--yes", action="store_true", help="confirm: the server is stopped and you want to restore")
    a = ap.parse_args(argv)
    if a.cmd == "backup":
        print(f"backup written to {backup(a.dest)}")
    elif a.cmd == "verify":
        res = verify(a.backup_dir)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    else:
        if not a.yes:
            print("Stop the server first, then re-run with --yes.", file=sys.stderr)
            return 2
        print(json.dumps(restore(a.backup_dir), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
