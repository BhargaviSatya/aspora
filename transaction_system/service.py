"""TransactionService: the public API. Orchestrates validation, strategies,
units of work, the transaction lifecycle and error logging."""

from __future__ import annotations

import logging
from collections.abc import Callable

from .exceptions import TransactionError, ValidationError
from .models import MAX_INT, Account, Transaction, TransactionType, new_id
from .strategies import TransactionStrategy, default_strategies
from .unit_of_work import UnitOfWork
from .validation import ValidationPipeline, default_validators

logger = logging.getLogger(__name__)


class TransactionService:
    def __init__(
        self,
        uow_factory: Callable[..., UnitOfWork],
        strategies: dict[TransactionType, TransactionStrategy] | None = None,
        validators: dict[TransactionType, ValidationPipeline] | None = None,
    ) -> None:
        """``uow_factory(read_only=False)`` returns a new UnitOfWork, e.g.
        ``Database.unit_of_work``. Strategies and validators are looked up
        by type, so a new type is a new entry in each dict."""
        self._uow_factory = uow_factory
        self._strategies = strategies if strategies is not None else default_strategies()
        self._validators = validators if validators is not None else default_validators()
        for kind in TransactionType:
            if kind not in self._strategies or kind not in self._validators:
                raise ValueError(f"no strategy or validator configured for {kind.value}")

    # --- accounts ---------------------------------------------------------

    def create_account(self, owner: str, initial_balance: int = 0) -> Account:
        if not owner or not owner.strip():
            raise ValidationError("owner must not be empty")
        _require_int(initial_balance)
        if initial_balance < 0:
            raise ValidationError("initial balance cannot be negative")

        account = Account(new_id(), owner.strip())
        opening = Transaction(TransactionType.DEPOSIT, initial_balance, destination_id=account.account_id)
        try:
            # One unit of work: the account and its opening deposit are
            # committed together, or neither exists.
            with self._uow_factory() as uow:
                uow.accounts.add(account)
                if initial_balance:
                    # Same validators and strategy as a normal deposit.
                    self._apply(opening, uow)
                    uow.transactions.add(opening.completed())
                uow.commit()
        except TransactionError as exc:
            logger.warning("Account creation failed: owner=%r %s", account.owner, _context(opening.failed(str(exc))))
            raise
        except Exception as exc:
            logger.exception(
                "Account creation failed unexpectedly: owner=%r %s",
                account.owner,
                _context(opening.failed(f"internal error: {type(exc).__name__}")),
            )
            raise
        account.balance = initial_balance
        return account

    def get_balance(self, account_id: str) -> int:
        with self._uow_factory(read_only=True) as uow:
            return uow.accounts.get(account_id).balance

    def get_history(self, account_id: str) -> list[Transaction]:
        """All transactions involving the account (any status), newest first."""
        with self._uow_factory(read_only=True) as uow:
            uow.accounts.get(account_id)  # AccountNotFoundError for unknown ids
            return uow.transactions.list_for_account(account_id)

    # --- money movement ---------------------------------------------------

    def deposit(self, account_id: str, amount: int) -> Transaction:
        return self._process(Transaction(TransactionType.DEPOSIT, amount, destination_id=account_id))

    def withdraw(self, account_id: str, amount: int) -> Transaction:
        return self._process(Transaction(TransactionType.WITHDRAWAL, amount, source_id=account_id))

    def transfer(self, source_id: str, destination_id: str, amount: int) -> Transaction:
        return self._process(
            Transaction(TransactionType.TRANSFER, amount, source_id=source_id, destination_id=destination_id)
        )

    def _process(self, txn: Transaction) -> Transaction:
        """Lifecycle: PENDING -> COMPLETED, or PENDING -> FAILED.

        1. Commit the request as PENDING (it is on record even if we crash).
        2. In ONE write transaction: validate, move money, mark COMPLETED,
           commit. Either all of it happens or none of it does.
        3. On failure the unit of work has rolled back; record FAILED in a
           new unit of work, log, and re-raise.
        """
        _require_int(txn.amount)  # malformed input: rejected, not recorded

        with self._uow_factory() as uow:
            uow.transactions.add(txn)
            uow.commit()

        try:
            with self._uow_factory() as uow:
                self._apply(txn, uow)
                completed = txn.completed()
                uow.transactions.update_status(completed)
                uow.commit()
        except TransactionError as exc:
            failed = txn.failed(str(exc))
            logger.warning("Transaction failed: %s", _context(failed))
            self._record_failure(failed)
            raise
        except Exception as exc:
            failed = txn.failed(f"internal error: {type(exc).__name__}")
            logger.exception("Transaction failed unexpectedly: %s", _context(failed))
            self._record_failure(failed)
            raise

        logger.info("Transaction completed: %s", _context(completed))
        return completed

    def _apply(self, txn: Transaction, uow: UnitOfWork) -> None:
        """Validate and move the money inside the caller's unit of work."""
        self._validators[txn.type].validate(txn, uow.accounts)
        self._strategies[txn.type].execute(txn, uow.accounts)

    def _record_failure(self, failed: Transaction) -> None:
        try:
            with self._uow_factory() as uow:
                uow.transactions.update_status(failed)
                uow.commit()
        except Exception:
            # Never hide the original error; the row stays PENDING and the
            # log shows why it could not be marked FAILED.
            logger.exception("Could not record FAILED status: %s", _context(failed))


def _context(txn: Transaction) -> str:
    """Log fields that identify a transaction and explain its outcome."""
    fields = (
        f"transaction_id={txn.transaction_id} type={txn.type.value} amount={txn.amount!r} "
        f"source_id={txn.source_id} destination_id={txn.destination_id} "
        f"created_at={txn.created_at.isoformat()}"
    )
    if txn.updated_at is not None:
        fields += f" {txn.status.value.lower()}_at={txn.updated_at.isoformat()}"
    if txn.failure_reason is not None:
        fields += f" reason={txn.failure_reason!r}"
    return fields


def _require_int(amount: object) -> None:
    # bool is a subclass of int; floats would lose precision.
    if isinstance(amount, bool) or not isinstance(amount, int) or abs(amount) > MAX_INT:
        raise ValidationError(f"amount must be an integer number of minor units, got {amount!r}")
