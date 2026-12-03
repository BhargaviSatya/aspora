import logging
import sqlite3

import pytest

from tests.conftest import balance_of
from transaction_system import (
    AccountNotFoundError,
    InsufficientFundsError,
    TransactionLimits,
    TransactionService,
    TransactionStatus,
    TransactionType,
    ValidationError,
    default_validators,
)
from transaction_system.strategies import default_strategies


@pytest.fixture
def ab(service):
    a = service.create_account("Alice", 100)
    b = service.create_account("Bob", 50)
    return a.account_id, b.account_id


def statuses(service, account_id):
    return [(t.type, t.amount, t.status) for t in service.get_history(account_id)]


# --- accounts -----------------------------------------------------------------


def test_create_account_with_opening_deposit(service):
    account = service.create_account("Alice", 500)
    assert account.balance == 500
    assert service.get_balance(account.account_id) == 500
    assert statuses(service, account.account_id) == [
        (TransactionType.DEPOSIT, 500, TransactionStatus.COMPLETED)
    ]


def test_create_account_with_zero_balance_has_no_history(service):
    account = service.create_account("Alice")
    assert service.get_balance(account.account_id) == 0
    assert service.get_history(account.account_id) == []


@pytest.mark.parametrize(("owner", "initial"), [("", 0), ("  ", 0), ("Alice", -1), ("Alice", 1.5)])
def test_create_account_rejects_bad_input(service, owner, initial):
    with pytest.raises(ValidationError):
        service.create_account(owner, initial)


def row_counts(db):
    conn = sqlite3.connect(db.path)
    try:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("accounts", "transactions"))
    finally:
        conn.close()


def test_failed_opening_deposit_leaves_no_account(service, db, caplog):
    """Regression: account + opening deposit are one atomic unit."""
    with caplog.at_level(logging.WARNING), pytest.raises(ValidationError, match="outside limits"):
        service.create_account("Alice", 10_000_001)  # over the 100,000.00 maximum
    assert row_counts(db) == (0, 0)
    assert "Account creation failed: owner='Alice'" in caplog.text
    assert "amount=10000001" in caplog.text and "outside limits" in caplog.text


class ExplodingDeposit:
    def execute(self, txn, accounts):
        raise RuntimeError("disk on fire")


def test_unexpected_error_in_opening_deposit_leaves_no_account(db, caplog):
    strategies = {**default_strategies(), TransactionType.DEPOSIT: ExplodingDeposit()}
    service = TransactionService(db.unit_of_work, strategies=strategies)
    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match="disk on fire"):
        service.create_account("Alice", 100)
    assert row_counts(db) == (0, 0)
    assert "Account creation failed unexpectedly" in caplog.text and "disk on fire" in caplog.text


def test_unknown_account_queries(service):
    with pytest.raises(AccountNotFoundError):
        service.get_balance("nope")
    with pytest.raises(AccountNotFoundError):
        service.get_history("nope")


# --- happy paths ---------------------------------------------------------------


def test_deposit(service, ab):
    a, _ = ab
    txn = service.deposit(a, 25)
    assert txn.status is TransactionStatus.COMPLETED
    assert service.get_balance(a) == 125


def test_withdraw(service, ab):
    a, _ = ab
    service.withdraw(a, 100)
    assert service.get_balance(a) == 0


def test_transfer_and_history_on_both_sides(service, ab):
    a, b = ab
    txn = service.transfer(a, b, 30)
    assert (service.get_balance(a), service.get_balance(b)) == (70, 80)
    assert service.get_history(a)[0] == txn
    assert service.get_history(b)[0] == txn


# --- business failures: raised, rolled back, recorded as FAILED ------------------


@pytest.mark.parametrize(
    ("operation", "error"),
    [
        (lambda s, a, b: s.withdraw(a, 101), InsufficientFundsError),
        (lambda s, a, b: s.transfer(a, b, 101), InsufficientFundsError),
        (lambda s, a, b: s.transfer(a, a, 1), ValidationError),
        (lambda s, a, b: s.transfer(a, "ghost", 1), AccountNotFoundError),
        (lambda s, a, b: s.deposit(a, 0), ValidationError),
        (lambda s, a, b: s.deposit(a, -5), ValidationError),
        (lambda s, a, b: s.deposit(a, 10_000_001), ValidationError),  # over 100,000.00
    ],
)
def test_business_failure_is_recorded_and_changes_nothing(service, ab, operation, error):
    a, b = ab
    with pytest.raises(error) as exc:
        operation(service, a, b)
    assert (service.get_balance(a), service.get_balance(b)) == (100, 50)
    latest = service.get_history(a)[0]
    assert latest.status is TransactionStatus.FAILED
    assert latest.failure_reason == str(exc.value)


def test_failed_request_for_unknown_account_is_still_stored(service, db):
    with pytest.raises(AccountNotFoundError):
        service.deposit("ghost", 10)
    with db.unit_of_work(read_only=True) as uow:
        [record] = uow.transactions.list_for_account("ghost")
    assert record.status is TransactionStatus.FAILED


@pytest.mark.parametrize("amount", [1.5, "10", True, None, 2**63])
def test_malformed_amount_rejected_without_record(service, ab, amount):
    a, _ = ab
    before = len(service.get_history(a))
    with pytest.raises(ValidationError):
        service.deposit(a, amount)
    assert len(service.get_history(a)) == before


def test_business_failure_is_logged_with_context(service, ab, caplog):
    a, _ = ab
    with caplog.at_level(logging.WARNING), pytest.raises(InsufficientFundsError):
        service.withdraw(a, 1000)
    failed = service.get_history(a)[0]
    [record] = [r for r in caplog.records if r.levelno == logging.WARNING]
    message = record.getMessage()
    for expected in (
        f"transaction_id={failed.transaction_id}",
        "type=WITHDRAWAL",
        "amount=1000",
        f"source_id={a}",
        "destination_id=None",
        f"created_at={failed.created_at.isoformat()}",
        "failed_at=",
        f"reason={failed.failure_reason!r}",
    ):
        assert expected in message


# --- unexpected failure: rollback, FAILED "internal error", logged, re-raised -----


class ExplodingTransfer:
    """Writes the debit, then crashes before the credit."""

    def execute(self, txn, accounts):
        source = accounts.get(txn.source_id)
        source.debit(txn.amount)
        accounts.update(source)
        raise RuntimeError("disk on fire")


def test_unexpected_error_rolls_back_partial_update(db, caplog):
    strategies = {**default_strategies(), TransactionType.TRANSFER: ExplodingTransfer()}
    service = TransactionService(db.unit_of_work, strategies=strategies)
    a = service.create_account("Alice", 100).account_id
    b = service.create_account("Bob", 0).account_id

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match="disk on fire"):
        service.transfer(a, b, 40)

    assert (balance_of(db, a), balance_of(db, b)) == (100, 0)  # debit was rolled back
    latest = service.get_history(a)[0]
    assert latest.status is TransactionStatus.FAILED
    assert latest.failure_reason == "internal error: RuntimeError"
    assert "Transaction failed unexpectedly" in caplog.text and "disk on fire" in caplog.text
    assert f"transaction_id={latest.transaction_id}" in caplog.text
    assert f"source_id={a} destination_id={b}" in caplog.text
    assert "reason='internal error: RuntimeError'" in caplog.text


# --- configuration / extensibility ---------------------------------------------


def test_configurable_limits_per_type(db):
    limits = TransactionLimits(per_type_max={TransactionType.WITHDRAWAL: 500})
    service = TransactionService(db.unit_of_work, validators=default_validators(limits))
    a = service.create_account("Alice", 10_000).account_id
    service.withdraw(a, 500)
    with pytest.raises(ValidationError):
        service.withdraw(a, 501)
    service.deposit(a, 5_000)  # other types keep the default maximum


def test_extra_rule_added_without_changing_existing_code(db):
    class BlockedAccountRule:
        def validate(self, txn, accounts):
            if txn.source_id == blocked:
                raise ValidationError("account is blocked")

    validators = default_validators()
    validators[TransactionType.WITHDRAWAL].rules.append(BlockedAccountRule())
    service = TransactionService(db.unit_of_work, validators=validators)
    blocked = service.create_account("Mallory", 100).account_id
    with pytest.raises(ValidationError, match="blocked"):
        service.withdraw(blocked, 1)


def test_missing_strategy_or_validator_fails_at_startup(db):
    strategies = default_strategies()
    del strategies[TransactionType.TRANSFER]
    with pytest.raises(ValueError, match="TRANSFER"):
        TransactionService(db.unit_of_work, strategies=strategies)
    validators = default_validators()
    del validators[TransactionType.DEPOSIT]
    with pytest.raises(ValueError, match="DEPOSIT"):
        TransactionService(db.unit_of_work, validators=validators)
