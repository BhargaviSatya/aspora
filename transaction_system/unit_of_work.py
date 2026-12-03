"""Unit of Work: one database transaction plus the repositories bound to it.

    with database.unit_of_work() as uow:
        account = uow.accounts.get(account_id)
        ...
        uow.commit()          # leaving the block without commit = rollback
"""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from .repositories import (
    AccountRepository,
    SQLiteAccountRepository,
    SQLiteTransactionRepository,
    TransactionRepository,
)

if TYPE_CHECKING:
    from .database import Database


class UnitOfWork(ABC):
    """What the service depends on (Dependency Inversion)."""

    accounts: AccountRepository
    transactions: TransactionRepository

    @abstractmethod
    def __enter__(self) -> UnitOfWork: ...

    @abstractmethod
    def __exit__(self, exc_type, exc, tb) -> None: ...

    @abstractmethod
    def commit(self) -> None: ...


class SQLiteUnitOfWork(UnitOfWork):
    """Opens its own connection, so units of work never share a connection
    or a thread.

    * write (default): ``BEGIN IMMEDIATE`` takes SQLite's single write lock
      up front, so concurrent read-modify-write of balances is serialized.
      Other writers wait up to the busy timeout.
    * read_only: plain ``BEGIN`` reads a consistent WAL snapshot without
      blocking writers or being blocked by them.
    """

    def __init__(self, database: Database, read_only: bool = False) -> None:
        self._database = database
        self._read_only = read_only
        self._conn: sqlite3.Connection | None = None

    def __enter__(self) -> SQLiteUnitOfWork:
        conn = self._database.connect()
        try:
            conn.execute("BEGIN" if self._read_only else "BEGIN IMMEDIATE")
        except BaseException:
            conn.close()
            raise
        self._conn = conn
        self.accounts = SQLiteAccountRepository(conn)
        self.transactions = SQLiteTransactionRepository(conn)
        return self

    def commit(self) -> None:
        assert self._conn is not None, "commit() outside 'with'"
        self._conn.execute("COMMIT")

    def __exit__(self, exc_type, exc, tb) -> None:
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            if conn.in_transaction:  # not committed (exception or forgotten)
                conn.execute("ROLLBACK")
        finally:
            conn.close()
