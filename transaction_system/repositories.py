"""Repository pattern: interfaces (Protocols) and their SQLite implementations.

Repositories run SQL on the connection of the unit of work that created them
and never commit; the unit of work owns the transaction boundary.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Protocol

from .exceptions import AccountNotFoundError, InvalidStateError
from .models import Account, Transaction, TransactionStatus, TransactionType


class AccountRepository(Protocol):
    def add(self, account: Account) -> None: ...
    def get(self, account_id: str) -> Account: ...  # raises AccountNotFoundError
    def update(self, account: Account) -> None: ...


class TransactionRepository(Protocol):
    def add(self, txn: Transaction) -> None: ...
    def update_status(self, txn: Transaction) -> None: ...
    def list_for_account(self, account_id: str) -> list[Transaction]: ...


class SQLiteAccountRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, account: Account) -> None:
        self._conn.execute(
            "INSERT INTO accounts (account_id, owner, balance) VALUES (?, ?, ?)",
            (account.account_id, account.owner, account.balance),
        )

    def get(self, account_id: str) -> Account:
        row = self._conn.execute(
            "SELECT account_id, owner, balance FROM accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if row is None:
            raise AccountNotFoundError(account_id)
        return Account(row["account_id"], row["owner"], row["balance"])

    def update(self, account: Account) -> None:
        cursor = self._conn.execute(
            "UPDATE accounts SET balance = ? WHERE account_id = ?",
            (account.balance, account.account_id),
        )
        if cursor.rowcount != 1:
            raise AccountNotFoundError(account.account_id)


class SQLiteTransactionRepository:
    _COLUMNS = (
        "transaction_id, type, amount, source_id, destination_id, "
        "status, failure_reason, created_at, updated_at"
    )

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(self, txn: Transaction) -> None:
        self._conn.execute(
            f"INSERT INTO transactions ({self._COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                txn.transaction_id,
                txn.type.value,
                txn.amount,
                txn.source_id,
                txn.destination_id,
                txn.status.value,
                txn.failure_reason,
                _to_text(txn.created_at),
                _to_text(txn.updated_at),
            ),
        )

    def update_status(self, txn: Transaction) -> None:
        """Move a stored PENDING row to ``txn``'s terminal status.

        The ``status = 'PENDING'`` guard means a terminal row is never
        changed, even if two callers race to finish the same transaction.
        """
        cursor = self._conn.execute(
            "UPDATE transactions SET status = ?, failure_reason = ?, updated_at = ? "
            "WHERE transaction_id = ? AND status = 'PENDING'",
            (txn.status.value, txn.failure_reason, _to_text(txn.updated_at), txn.transaction_id),
        )
        if cursor.rowcount != 1:
            raise InvalidStateError(f"{txn.transaction_id} is missing or no longer PENDING")

    def list_for_account(self, account_id: str) -> list[Transaction]:
        """Newest first. Each side of the OR uses its own index."""
        rows = self._conn.execute(
            f"SELECT {self._COLUMNS} FROM transactions "
            "WHERE source_id = ? OR destination_id = ? "
            "ORDER BY created_at DESC, rowid DESC",
            (account_id, account_id),
        )
        return [_to_transaction(row) for row in rows]


def _to_text(value: datetime | None) -> str | None:
    # Fixed-width ISO-8601 UTC, so sorting the text sorts by time.
    return None if value is None else value.isoformat(timespec="microseconds")


def _to_transaction(row: sqlite3.Row) -> Transaction:
    return Transaction(
        transaction_id=row["transaction_id"],
        type=TransactionType(row["type"]),
        amount=row["amount"],
        source_id=row["source_id"],
        destination_id=row["destination_id"],
        status=TransactionStatus(row["status"]),
        failure_reason=row["failure_reason"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]) if row["updated_at"] else None,
    )
