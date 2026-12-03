"""Database, unit of work, repositories and strategies against real SQLite."""

import sqlite3

import pytest

from tests.conftest import balance_of
from transaction_system import (
    Account,
    AccountNotFoundError,
    Database,
    InsufficientFundsError,
    InvalidStateError,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from transaction_system.strategies import DepositStrategy, TransferStrategy, WithdrawalStrategy


@pytest.fixture
def seeded(db):
    with db.unit_of_work() as uow:
        uow.accounts.add(Account("a", "Alice", 100))
        uow.accounts.add(Account("b", "Bob", 50))
        uow.commit()
    return db


@pytest.fixture
def raw(db):
    """A plain connection that bypasses the repositories, closed after the test."""
    conn = sqlite3.connect(db.path, isolation_level=None)
    yield conn
    conn.close()


# --- database -----------------------------------------------------------------


def test_initialize_enables_wal_and_is_repeatable(db, raw):
    db.initialize()
    assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_in_memory_database_rejected():
    with pytest.raises(ValueError):
        Database(":memory:")


def test_history_query_uses_both_indexes(raw):
    plan = str(raw.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM transactions WHERE source_id = ? OR destination_id = ?",
        ("a", "a"),
    ).fetchall())
    assert "ix_transactions_source" in plan and "ix_transactions_destination" in plan


@pytest.mark.parametrize("sql", [
    "INSERT INTO accounts VALUES ('x', 'X', -1)",
    "INSERT INTO accounts VALUES ('x', 'X', 1.5)",
    "INSERT INTO transactions VALUES ('t', 'DEPOSIT', 0, NULL, 'a', 'COMPLETED', NULL, 'now', NULL)",
    "INSERT INTO transactions VALUES ('t', 'DEPOSIT', 1, NULL, 'a', 'FAILED', NULL, 'now', NULL)",
    "INSERT INTO transactions VALUES ('t', 'DEPOSIT', 1, NULL, 'a', 'PENDING', 'why', 'now', NULL)",
    "INSERT INTO transactions VALUES ('t', 'DEPOSIT', 1, NULL, 'a', 'DONE', NULL, 'now', NULL)",
])
def test_schema_rejects_invalid_rows(raw, sql):
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(sql)


@pytest.mark.parametrize("sql", [
    "UPDATE transactions SET status = 'FAILED', failure_reason = 'x' WHERE transaction_id = ?",
    "DELETE FROM transactions WHERE transaction_id = ?",
])
def test_completed_rows_cannot_be_changed_or_deleted(db, raw, sql):
    txn = Transaction(TransactionType.DEPOSIT, 5, destination_id="a").completed()
    with db.unit_of_work() as uow:
        uow.transactions.add(txn)
        uow.commit()
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(sql, (txn.transaction_id,))


# --- unit of work ---------------------------------------------------------------


def test_commit_persists(seeded):
    assert balance_of(seeded, "a") == 100


def test_leaving_without_commit_rolls_back(seeded):
    with seeded.unit_of_work() as uow:
        uow.accounts.update(Account("a", "Alice", 1))
    assert balance_of(seeded, "a") == 100


def test_exception_rolls_back_and_propagates(seeded):
    with pytest.raises(RuntimeError):
        with seeded.unit_of_work() as uow:
            uow.accounts.update(Account("a", "Alice", 1))
            raise RuntimeError("boom")
    assert balance_of(seeded, "a") == 100


def test_each_unit_of_work_has_its_own_connection_and_closes_it(seeded):
    with seeded.unit_of_work(read_only=True) as first, seeded.unit_of_work(read_only=True) as second:
        assert first._conn is not second._conn
        conn = first._conn
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_reader_is_not_blocked_by_writer_and_sees_committed_data(seeded):
    with seeded.unit_of_work() as writer:
        writer.accounts.update(Account("a", "Alice", 999))
        assert balance_of(seeded, "a") == 100  # uncommitted change invisible


def test_second_writer_waits_then_times_out(tmp_path):
    db = Database(tmp_path / "busy.db", busy_timeout_ms=50)
    db.initialize()
    with db.unit_of_work():  # holds the write lock (BEGIN IMMEDIATE)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            with db.unit_of_work():
                pass


# --- repositories ---------------------------------------------------------------


def test_account_not_found(seeded):
    with seeded.unit_of_work() as uow:
        with pytest.raises(AccountNotFoundError):
            uow.accounts.get("nope")
        with pytest.raises(AccountNotFoundError):
            uow.accounts.update(Account("nope", "X", 1))


def test_guarded_status_update(db):
    pending = Transaction(TransactionType.DEPOSIT, 5, destination_id="a")
    with db.unit_of_work() as uow:
        uow.transactions.add(pending)
        uow.transactions.update_status(pending.completed())
        with pytest.raises(InvalidStateError):  # row is no longer PENDING
            uow.transactions.update_status(pending.failed("late"))
        with pytest.raises(InvalidStateError):  # row does not exist
            uow.transactions.update_status(Transaction(TransactionType.DEPOSIT, 1, destination_id="a").completed())
        uow.commit()
    with db.unit_of_work(read_only=True) as uow:
        [stored] = uow.transactions.list_for_account("a")
    assert stored.status is TransactionStatus.COMPLETED


def test_history_matches_either_side_newest_first_and_round_trips(db):
    txns = [
        Transaction(TransactionType.DEPOSIT, 1, destination_id="a"),
        Transaction(TransactionType.TRANSFER, 2, source_id="a", destination_id="b"),
        Transaction(TransactionType.DEPOSIT, 3, destination_id="b"),
        Transaction(TransactionType.WITHDRAWAL, 4, source_id="a").failed("no money"),
    ]
    with db.unit_of_work() as uow:
        for txn in txns:
            uow.transactions.add(txn)
        uow.commit()
    with db.unit_of_work(read_only=True) as uow:
        history = uow.transactions.list_for_account("a")
    assert history == [txns[3], txns[1], txns[0]]


# --- strategies -----------------------------------------------------------------


def run(db, strategy, txn):
    with db.unit_of_work() as uow:
        strategy.execute(txn, uow.accounts)
        uow.commit()


def test_deposit_strategy(seeded):
    run(seeded, DepositStrategy(), Transaction(TransactionType.DEPOSIT, 25, destination_id="a"))
    assert balance_of(seeded, "a") == 125


def test_withdrawal_strategy(seeded):
    run(seeded, WithdrawalStrategy(), Transaction(TransactionType.WITHDRAWAL, 100, source_id="a"))
    assert balance_of(seeded, "a") == 0


def test_withdrawal_strategy_never_overdraws(seeded):
    with pytest.raises(InsufficientFundsError):
        run(seeded, WithdrawalStrategy(), Transaction(TransactionType.WITHDRAWAL, 101, source_id="a"))
    assert balance_of(seeded, "a") == 100


def test_transfer_strategy_moves_money(seeded):
    run(seeded, TransferStrategy(), Transaction(TransactionType.TRANSFER, 30, source_id="b", destination_id="a"))
    assert (balance_of(seeded, "a"), balance_of(seeded, "b")) == (130, 20)


@pytest.mark.parametrize(("src", "dst", "amount"), [("a", "b", 101), ("a", "x", 1)])
def test_failed_transfer_changes_nothing(seeded, src, dst, amount):
    with pytest.raises((InsufficientFundsError, AccountNotFoundError)):
        run(seeded, TransferStrategy(), Transaction(TransactionType.TRANSFER, amount, source_id=src, destination_id=dst))
    assert (balance_of(seeded, "a"), balance_of(seeded, "b")) == (100, 50)
