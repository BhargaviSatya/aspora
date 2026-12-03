import pytest

from transaction_system import Database, TransactionService


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    database.initialize()
    return database


@pytest.fixture
def service(db):
    return TransactionService(db.unit_of_work)


def balance_of(db, account_id):
    with db.unit_of_work(read_only=True) as uow:
        return uow.accounts.get(account_id).balance
