"""Many threads, one shared service, one database file."""

import random
from concurrent.futures import ThreadPoolExecutor

from transaction_system import InsufficientFundsError, TransactionError, TransactionStatus, TransactionType

THREADS = 8


def test_concurrent_deposits_lose_no_updates(service):
    account = service.create_account("Alice").account_id
    per_thread = 25

    def work():
        for _ in range(per_thread):
            service.deposit(account, 1)

    with ThreadPoolExecutor(THREADS) as pool:
        for future in [pool.submit(work) for _ in range(THREADS)]:
            future.result()
    assert service.get_balance(account) == THREADS * per_thread


def test_concurrent_withdrawals_never_overdraw(service):
    account = service.create_account("Alice", 1_000).account_id
    attempts = 40  # 40 x 30 = 1200 requested, only 33 can succeed

    def withdraw(_):
        try:
            service.withdraw(account, 30)
            return True
        except InsufficientFundsError:
            return False

    with ThreadPoolExecutor(THREADS) as pool:
        results = list(pool.map(withdraw, range(attempts)))

    assert sum(results) == 1_000 // 30
    assert service.get_balance(account) == 1_000 % 30
    history = service.get_history(account)
    failed = [t for t in history if t.status is TransactionStatus.FAILED]
    assert len(failed) == attempts - sum(results)


def test_random_concurrent_transfers_preserve_money_and_ledger(service):
    accounts = [service.create_account(f"user{i}", 1_000).account_id for i in range(5)]
    total_before = sum(service.get_balance(a) for a in accounts)
    per_thread = 30

    def work(seed):
        rng = random.Random(seed)
        outcomes = 0
        for _ in range(per_thread):
            src, dst = rng.sample(accounts, 2)
            try:
                service.transfer(src, dst, rng.randint(1, 400))
            except TransactionError:
                pass
            outcomes += 1
        return outcomes

    with ThreadPoolExecutor(THREADS) as pool:
        calls = sum(pool.map(work, range(THREADS)))

    balances = {a: service.get_balance(a) for a in accounts}
    assert sum(balances.values()) == total_before
    assert all(balance >= 0 for balance in balances.values())

    # Every call ended in exactly one terminal record, and the completed
    # records explain each balance exactly.
    transfers = {
        t.transaction_id: t
        for a in accounts
        for t in service.get_history(a)
        if t.type is TransactionType.TRANSFER
    }
    assert len(transfers) == calls
    assert all(t.status is not TransactionStatus.PENDING for t in transfers.values())
    for account in accounts:
        expected = 1_000
        for t in transfers.values():
            if t.status is TransactionStatus.COMPLETED:
                expected += t.amount * ((t.destination_id == account) - (t.source_id == account))
        assert balances[account] == expected
