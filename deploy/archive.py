"""Offline operations on a single trusted, stopped notebook DB. Use a private vault per profile."""

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


def check(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"materials", "questions", "attempts", "graphs", "diagnoses", "images"} <= tables:
        raise ValueError("Unrecognized database")
    if (
        db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Integrity check failed")


def copy(src, dst):
    with closing(sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        check(db)
        with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
            path = Path(folder) / "copy.db"
            with closing(sqlite3.connect(path)) as target:
                db.backup(target)
                check(target)
            path.chmod(0o600)
            os.link(path, dst)  # Exclusive, never overwrite a live database.


def vault(src, folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise PermissionError("Use a private directory (0700)")
    identity = folder / "source"
    if not identity.exists():
        with identity.open("x") as out:
            out.write(str(src.resolve()))
    if identity.read_text() != str(src.resolve()):
        raise ValueError("Wrong profile vault")


def snapshot(src, folder, days):
    if not 1 <= days <= 365:
        raise ValueError("Expected 1-365 days")
    vault(src, folder)
    path = folder / (uuid.uuid4().hex + ".db")
    copy(src, path)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    expires = datetime.now(timezone.utc) + timedelta(days=days)
    path.with_suffix(".json").write_text(json.dumps(dict(expires=expires.isoformat(), sha256=digest)))
    return path


def restore(path, destination):
    meta = json.loads(path.with_suffix(".json").read_text())
    if meta.get("revoked") or datetime.fromisoformat(meta["expires"]) <= datetime.now(timezone.utc):
        raise ValueError("Snapshot revoked or expired")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != meta["sha256"]:
            raise ValueError("Snapshot digest mismatch")
    copy(path, destination)


def erase(src, folder):
    vault(src, folder)
    with closing(sqlite3.connect(src.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        check(db)
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN EXCLUSIVE")
        for path in folder.glob("*.json"):
            if len(path.stem) != 32 or not path.with_suffix(".db").is_file():
                continue
            meta = json.loads(path.read_text())
            path.write_text(json.dumps(dict(meta, revoked=True)))
        for table in (
            "transfers",
            "diagnoses",
            "delays",
            "practice",
            "approvals",
            "images",
            "grants",
            "attempts",
            "questions",
            "materials",
            "operations",
            "requests",
            "graphs",
        ):
            db.execute("DELETE FROM " + table)
        db.commit()
        db.execute("VACUUM")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("snapshot", "restore", "erase"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, help="vault directory or new restore file")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "snapshot":
        print(snapshot(args.source, args.destination, args.days))
    elif args.action == "restore":
        restore(args.source, args.destination)
    elif input("Retire this profile? Enter its absolute DB path to erase all records: ") == str(
        args.source.resolve()
    ):
        erase(args.source, args.destination)
    else:
        raise SystemExit("Cancelled")
