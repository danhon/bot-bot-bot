"""Local console generations, per-account locks, and send receipts."""

from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat


class Store:
    def __init__(self, root: Path):
        self.root = root

    def prepare(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = self.root.lstat().st_mode
        if not stat.S_ISDIR(mode) or stat.S_IMODE(mode) != 0o700:
            raise PermissionError("Console state requires a mode-700 directory")

    @contextmanager
    def lock(self, key):
        self.prepare()
        fd = os.open(self.root / f"account-{key}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    @contextmanager
    def database(self):
        self.prepare()
        with closing(sqlite3.connect(self.root / "console.sqlite3", timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, generation INTEGER NOT NULL,
                    status TEXT NOT NULL, fingerprint TEXT NOT NULL, identity TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sends (
                    id TEXT PRIMARY KEY, account TEXT NOT NULL, digest TEXT NOT NULL, receipt TEXT
                );
                CREATE TABLE IF NOT EXISTS send_acknowledgments (id TEXT PRIMARY KEY);
            """)
            yield db

    def states(self):
        with self.database() as db:
            return {row["id"]: row for row in db.execute("SELECT * FROM accounts")}

    def set_account(self, key, status, fingerprint, identity):
        with self.database() as db:
            row = db.execute("""
                INSERT INTO accounts VALUES (?, 1, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET generation = generation + 1, status = excluded.status,
                    fingerprint = excluded.fingerprint, identity = excluded.identity
                RETURNING generation
            """, (key, status, fingerprint, json.dumps(identity))).fetchone()
            return row["generation"]

    def reserve(self, request_id, account, digest):
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM sends WHERE id = ?", (request_id,)).fetchone()
            if row is not None:
                if row["account"] != account or row["digest"] != digest:
                    return "mismatch", None
                if row["receipt"] is None:
                    return "unknown", None
                return "confirmed", json.loads(row["receipt"])
            pending = self._pending(db).get(account, [])
            if pending:
                return "pending", pending
            db.execute("INSERT INTO sends VALUES (?, ?, ?, NULL)", (request_id, account, digest))
            return "new", None

    @staticmethod
    def _pending(db):
        result = {}
        for row in db.execute("""
            SELECT s.account, s.id FROM sends s
            WHERE s.receipt IS NULL AND s.digest != ''
              AND NOT EXISTS (SELECT 1 FROM send_acknowledgments a WHERE a.id = s.id)
            ORDER BY s.rowid
        """):
            result.setdefault(row["account"], []).append(row["id"])
        return result

    def pending(self):
        with self.database() as db:
            return self._pending(db)

    def release(self, request_id):
        with self.database() as db:
            db.execute("DELETE FROM sends WHERE id = ? AND receipt IS NULL", (request_id,))

    def confirm(self, request_id, receipt):
        with self.database() as db:
            db.execute("UPDATE sends SET receipt = ? WHERE id = ?", (json.dumps(receipt), request_id))

    def resolve(self, request_id, account):
        with self.database() as db:
            # A delayed request must be unable to publish after we have resolved its absence.
            db.execute("INSERT OR IGNORE INTO sends VALUES (?, ?, '', NULL)", (request_id, account))
            row = db.execute("SELECT * FROM sends WHERE id = ?", (request_id,)).fetchone()
            if row["account"] != account:
                return None
            if not row["digest"]:
                return {"state": "cancelled"}
            if row["receipt"] is None:
                db.execute("INSERT OR IGNORE INTO send_acknowledgments VALUES (?)", (request_id,))
                return {"state": "unknown"}
            return {"state": "confirmed", "receipt": json.loads(row["receipt"])}
