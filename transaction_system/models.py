"""Domain model. All money is ``int`` minor units (e.g. cents)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum

from .exceptions import InsufficientFundsError, InvalidStateError

# Largest value a SQLite INTEGER can hold.
MAX_INT = 2**63 - 1


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class TransactionType(str, Enum):
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    TRANSFER = "TRANSFER"


class TransactionStatus(str, Enum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass
class Account:
    """Loaded fresh inside each unit of work, so it is never shared between
    threads and can simply be mutated."""

    account_id: str
    owner: str
    balance: int = 0

    def credit(self, amount: int) -> None:
        self.balance += amount

    def debit(self, amount: int) -> None:
        if amount > self.balance:
            raise InsufficientFundsError(self.account_id, self.balance, amount)
        self.balance -= amount


@dataclass(frozen=True)
class Transaction:
    """Immutable: ``completed()`` / ``failed()`` return a new object, so the
    original stays PENDING if persisting the new state fails."""

    type: TransactionType
    amount: int
    source_id: str | None = None
    destination_id: str | None = None
    transaction_id: str = field(default_factory=new_id)
    status: TransactionStatus = TransactionStatus.PENDING
    failure_reason: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime | None = None

    def completed(self) -> Transaction:
        return self._finish(TransactionStatus.COMPLETED, None)

    def failed(self, reason: str) -> Transaction:
        return self._finish(TransactionStatus.FAILED, reason)

    def _finish(self, status: TransactionStatus, reason: str | None) -> Transaction:
        # PENDING -> COMPLETED | FAILED is the only legal transition.
        if self.status is not TransactionStatus.PENDING:
            raise InvalidStateError(f"{self.transaction_id} is already {self.status.value}")
        return replace(self, status=status, failure_reason=reason, updated_at=utc_now())
