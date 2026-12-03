"""Strategy pattern: one class per transaction type that moves the money.

Strategies only change balances through the repository they are given;
they never commit or roll back (the unit of work does).
"""

from __future__ import annotations

from typing import Protocol

from .models import Transaction, TransactionType
from .repositories import AccountRepository


class TransactionStrategy(Protocol):
    def execute(self, txn: Transaction, accounts: AccountRepository) -> None: ...


class DepositStrategy:
    def execute(self, txn: Transaction, accounts: AccountRepository) -> None:
        account = accounts.get(txn.destination_id)
        account.credit(txn.amount)
        accounts.update(account)


class WithdrawalStrategy:
    def execute(self, txn: Transaction, accounts: AccountRepository) -> None:
        account = accounts.get(txn.source_id)
        account.debit(txn.amount)  # raises InsufficientFundsError: last line of defence
        accounts.update(account)


class TransferStrategy:
    def execute(self, txn: Transaction, accounts: AccountRepository) -> None:
        source = accounts.get(txn.source_id)
        destination = accounts.get(txn.destination_id)
        source.debit(txn.amount)
        destination.credit(txn.amount)
        accounts.update(source)
        accounts.update(destination)


def default_strategies() -> dict[TransactionType, TransactionStrategy]:
    return {
        TransactionType.DEPOSIT: DepositStrategy(),
        TransactionType.WITHDRAWAL: WithdrawalStrategy(),
        TransactionType.TRANSFER: TransferStrategy(),
    }
