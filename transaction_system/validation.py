"""Composable, read-only validation rules and per-type limits.

A rule is any object with ``validate(txn, accounts)`` that raises a
TransactionError to reject. ``ValidationPipeline`` runs rules in order and
is itself a rule, so pipelines nest. Rules only *read* accounts; they run
inside the write transaction, so they see exactly the balances the strategy
will change (no check-then-act race).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .exceptions import InsufficientFundsError, ValidationError
from .models import MAX_INT, Transaction, TransactionType
from .repositories import AccountRepository

MINOR_UNITS_PER_UNIT = 100  # 100 cents = 1.00
DEFAULT_MAX_AMOUNT = 100_000 * MINOR_UNITS_PER_UNIT  # 100,000.00


@dataclass(frozen=True)
class TransactionLimits:
    """Per-transaction amount limits in minor units; ``per_type_max``
    overrides ``max_amount`` for specific types."""

    min_amount: int = 1
    max_amount: int = DEFAULT_MAX_AMOUNT
    per_type_max: dict[TransactionType, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 1 <= self.min_amount <= self.max_amount:
            raise ValueError("need 1 <= min_amount <= max_amount")

    def max_for(self, txn_type: TransactionType) -> int:
        return self.per_type_max.get(txn_type, self.max_amount)


class ValidationRule(Protocol):
    def validate(self, txn: Transaction, accounts: AccountRepository) -> None: ...


class PositiveAmountRule:
    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        if txn.amount <= 0:
            raise ValidationError(f"amount must be positive, got {txn.amount}")


class DistinctAccountsRule:
    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        if txn.source_id == txn.destination_id:
            raise ValidationError("source and destination accounts must differ")


class TransactionLimitRule:
    def __init__(self, limits: TransactionLimits) -> None:
        self._limits = limits

    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        low, high = self._limits.min_amount, self._limits.max_for(txn.type)
        if not low <= txn.amount <= high:
            raise ValidationError(f"amount {txn.amount} outside limits [{low}, {high}]")


class AccountExistsRule:
    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        for account_id in (txn.source_id, txn.destination_id):
            if account_id is not None:
                accounts.get(account_id)  # raises AccountNotFoundError


class SufficientBalanceRule:
    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        source = accounts.get(txn.source_id)
        if source.balance < txn.amount:
            raise InsufficientFundsError(source.account_id, source.balance, txn.amount)


class BalanceOverflowRule:
    def __init__(self, max_balance: int = MAX_INT) -> None:
        self._max_balance = max_balance

    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        destination = accounts.get(txn.destination_id)
        if destination.balance + txn.amount > self._max_balance:
            raise ValidationError(f"balance of {destination.account_id} would exceed {self._max_balance}")


class ValidationPipeline:
    """Runs rules in order; the first failure stops the pipeline."""

    def __init__(self, *rules: ValidationRule) -> None:
        self.rules = list(rules)

    def validate(self, txn: Transaction, accounts: AccountRepository) -> None:
        for rule in self.rules:
            rule.validate(txn, accounts)


def default_validators(limits: TransactionLimits | None = None) -> dict[TransactionType, ValidationPipeline]:
    """Which rules apply to which type. Cheap checks first, then account reads."""
    limit = TransactionLimitRule(limits or TransactionLimits())
    return {
        TransactionType.DEPOSIT: ValidationPipeline(
            PositiveAmountRule(), limit, AccountExistsRule(), BalanceOverflowRule()
        ),
        TransactionType.WITHDRAWAL: ValidationPipeline(
            PositiveAmountRule(), limit, AccountExistsRule(), SufficientBalanceRule()
        ),
        TransactionType.TRANSFER: ValidationPipeline(
            PositiveAmountRule(), DistinctAccountsRule(), limit,
            AccountExistsRule(), SufficientBalanceRule(), BalanceOverflowRule(),
        ),
    }
