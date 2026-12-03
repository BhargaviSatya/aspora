import dataclasses

import pytest

from transaction_system import (
    Account,
    InsufficientFundsError,
    InvalidStateError,
    Transaction,
    TransactionStatus,
    TransactionType,
)


def test_account_credit_and_debit():
    account = Account("a", "Alice", 100)
    account.credit(50)
    account.debit(150)
    assert account.balance == 0


def test_debit_more_than_balance_raises_and_leaves_balance():
    account = Account("a", "Alice", 100)
    with pytest.raises(InsufficientFundsError) as err:
        account.debit(101)
    assert (err.value.balance, err.value.amount) == (100, 101)
    assert account.balance == 100


def test_transaction_starts_pending_with_unique_id():
    a = Transaction(TransactionType.DEPOSIT, 10, destination_id="a")
    b = Transaction(TransactionType.DEPOSIT, 10, destination_id="a")
    assert a.status is TransactionStatus.PENDING
    assert a.transaction_id != b.transaction_id


def test_completed_and_failed_return_new_objects():
    pending = Transaction(TransactionType.DEPOSIT, 10, destination_id="a")
    done = pending.completed()
    failed = pending.failed("nope")
    assert pending.status is TransactionStatus.PENDING
    assert done.status is TransactionStatus.COMPLETED and done.updated_at is not None
    assert failed.status is TransactionStatus.FAILED and failed.failure_reason == "nope"


def test_terminal_states_are_final():
    pending = Transaction(TransactionType.DEPOSIT, 10, destination_id="a")
    with pytest.raises(InvalidStateError):
        pending.completed().failed("late")
    with pytest.raises(InvalidStateError):
        pending.failed("x").completed()


def test_transaction_is_immutable():
    txn = Transaction(TransactionType.DEPOSIT, 10, destination_id="a")
    with pytest.raises(dataclasses.FrozenInstanceError):
        txn.amount = 99
