"""Lightweight benchmark: python benchmark.py [operations] [threads]

Measures transfers per second (sequential and threaded), balance reads, and
history queries on a populated ledger. Numbers depend heavily on the disk:
every committed write is fsynced (SQLite's default synchronous=FULL).
"""

import random
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from transaction_system import Database, TransactionError, TransactionService


def timed(label: str, count: int, fn) -> None:
    start = time.perf_counter()
    fn()
    elapsed = time.perf_counter() - start
    print(f"{label:<34} {count:>6} ops  {elapsed:7.2f}s  {count / elapsed:9.0f} ops/s")


def main(operations: int = 1000, threads: int = 8) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "bench.db", busy_timeout_ms=30_000)
        db.initialize()
        service = TransactionService(db.unit_of_work)
        accounts = [service.create_account(f"user{i}", 1_000_000).account_id for i in range(50)]

        def transfers(n: int, seed: int) -> None:
            rng = random.Random(seed)
            for _ in range(n):
                src, dst = rng.sample(accounts, 2)
                try:
                    service.transfer(src, dst, rng.randint(1, 1000))
                except TransactionError:
                    pass

        timed("transfers, 1 thread", operations, lambda: transfers(operations, 0))

        def threaded() -> None:
            with ThreadPoolExecutor(threads) as pool:
                list(pool.map(lambda s: transfers(operations // threads, s), range(threads)))

        timed(f"transfers, {threads} threads", operations // threads * threads, threaded)

        reads = operations * 5
        timed("get_balance", reads, lambda: [service.get_balance(random.choice(accounts)) for _ in range(reads)])

        queries = 200
        timed("get_history (~80 rows each)", queries, lambda: [service.get_history(random.choice(accounts)) for _ in range(queries)])


if __name__ == "__main__":
    main(*(int(arg) for arg in sys.argv[1:3]))
