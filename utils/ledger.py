"""Durable claims and post references for scheduled bot runs."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    bot TEXT NOT NULL,
    did TEXT NOT NULL,
    slot TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('unknown', 'failed', 'posted')),
    UNIQUE (bot, did, slot)
);
CREATE TABLE IF NOT EXISTS posts (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    part INTEGER NOT NULL,
    uri TEXT NOT NULL,
    cid TEXT,
    PRIMARY KEY (run_id, part)
);
"""


class Ledger:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def claim(self, bot: str, did: str, slot: str) -> int | None:
        with self.db:
            cursor = self.db.execute(
                """INSERT INTO runs (bot, did, slot, status) VALUES (?, ?, ?, 'unknown')
                   ON CONFLICT (bot, did, slot) DO NOTHING RETURNING id""",
                (bot, did, slot),
            )
            row = cursor.fetchone()
            cursor.close()
        return row[0] if row else None

    def record_post(self, run_id: int, part: int, uri: str, cid: str | None) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO posts (run_id, part, uri, cid) VALUES (?, ?, ?, ?)",
                (run_id, part, uri, cid),
            )

    def finish(self, run_id: int, status: str) -> None:
        with self.db:
            self.db.execute("UPDATE runs SET status = ? WHERE id = ?", (status, run_id))


@contextmanager
def open_ledger(path: Path) -> Iterator[Ledger]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        yield Ledger(db)
