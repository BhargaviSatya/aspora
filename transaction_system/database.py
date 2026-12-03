"""Database setup: schema, connection settings, unit-of-work factory."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .unit_of_work import SQLiteUnitOfWork

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    owner      TEXT    NOT NULL,
    balance    INTEGER NOT NULL CHECK (typeof(balance) = 'integer' AND balance >= 0)
);

-- No foreign keys to accounts: a request naming an unknown account must
-- still be stored as FAILED for the audit trail.
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    type           TEXT    NOT NULL,
    amount         INTEGER NOT NULL CHECK (typeof(amount) = 'integer'),
    source_id      TEXT,
    destination_id TEXT,
    status         TEXT    NOT NULL CHECK (status IN ('PENDING', 'COMPLETED', 'FAILED')),
    failure_reason TEXT,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT,
    CHECK ((status = 'FAILED') = (failure_reason IS NOT NULL)),
    CHECK (status <> 'COMPLETED' OR amount > 0)
);

CREATE INDEX IF NOT EXISTS ix_transactions_source      ON transactions (source_id, created_at);
CREATE INDEX IF NOT EXISTS ix_transactions_destination ON transactions (destination_id, created_at);

-- The ledger is append-only and terminal rows are final.
CREATE TRIGGER IF NOT EXISTS trg_transactions_terminal_immutable
BEFORE UPDATE ON transactions WHEN OLD.status <> 'PENDING'
BEGIN SELECT RAISE(ABORT, 'terminal transaction is immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_transactions_no_delete
BEFORE DELETE ON transactions
BEGIN SELECT RAISE(ABORT, 'transactions are append-only'); END;
"""


class Database:
    def __init__(self, path: str | Path, busy_timeout_ms: int = 5000) -> None:
        if str(path) == ":memory:":
            # Every connection to :memory: is a separate empty database.
            raise ValueError("use a file path; each unit of work opens its own connection")
        self.path = Path(path)
        self.busy_timeout_ms = busy_timeout_ms

    def connect(self) -> sqlite3.Connection:
        # isolation_level=None: sqlite3 never issues BEGIN/COMMIT on its own;
        # the unit of work does it explicitly.
        # timeout: how long to wait for the write lock (SQLite busy timeout).
        conn = sqlite3.connect(
            self.path, timeout=self.busy_timeout_ms / 1000, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            # WAL: readers don't block the writer and vice versa. Persistent.
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    def unit_of_work(self, read_only: bool = False) -> SQLiteUnitOfWork:
        return SQLiteUnitOfWork(self, read_only)
