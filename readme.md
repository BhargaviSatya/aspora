# Transaction Management System

Accounts, deposits, withdrawals and transfers in Python 3.10+ with SQLite.
Standard library only; pytest for tests.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
pip install pytest
```

## Test

```bash
python -m pytest                # unit, storage, service and multi-threaded tests
```

## Demo

```bash
python demo.py
```

Creates a temporary database, runs successful and rejected operations, and
prints the logs, balances and transaction history.

## Benchmark

```bash
python benchmark.py             # defaults: 1000 operations, 8 threads
python benchmark.py 2000 4      # custom: operations threads
```

Reports transfers per second (1 thread and N threads), `get_balance` and
`get_history` throughput. Results depend mostly on disk speed.

## Usage

```python
from transaction_system import Database, TransactionService

db = Database("bank.db")
db.initialize()
service = TransactionService(db.unit_of_work)

alice = service.create_account("Alice", 100_00)   # amounts in minor units (cents)
bob = service.create_account("Bob")
service.transfer(alice.account_id, bob.account_id, 25_00)
print(service.get_balance(bob.account_id))        # 2500
```

See [REQUIREMENTS.md](REQUIREMENTS.md) and [DESIGN.md](DESIGN.md), including
its *Known limitations* section.
