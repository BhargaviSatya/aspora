# Design — Transaction Management System

## Run it

```bash
pip install pytest
python -m pytest          # 81 tests, including concurrency
python demo.py            # end-to-end walkthrough with logging
python benchmark.py       # optional args: operations threads (default 1000 8)
```

## Structure

```
transaction_system/
  models.py        TransactionType, TransactionStatus, Account, Transaction
  exceptions.py    TransactionError > ValidationError, AccountNotFoundError, InsufficientFundsError
  validation.py    TransactionLimits, ValidationRule, 6 rules, ValidationPipeline, default_validators()
  strategies.py    TransactionStrategy, Deposit/Withdrawal/TransferStrategy, default_strategies()
  repositories.py  AccountRepository / TransactionRepository protocols + SQLite implementations
  unit_of_work.py  UnitOfWork (abstract) + SQLiteUnitOfWork
  database.py      schema, connection settings, unit-of-work factory
  service.py       TransactionService: the public API
tests/             models, validation, storage, service, concurrency
demo.py, benchmark.py
```

Dependencies point one way: `service` → `validation`, `strategies` and
`unit_of_work` → `repositories` → `models` and `exceptions`. Only
`repositories`, `unit_of_work` and `database` know about SQLite.

## Domain model

* **Money** is `int` minor units. `0.1 + 0.2 != 0.3` in floating point; integers are exact.
  The service rejects floats, bools and values too large for SQLite's 64-bit INTEGER.
* **`Account`** is a small mutable dataclass with `credit()` and `debit()`.
  `debit()` raises `InsufficientFundsError`, so an overdraft is impossible even if validation were misconfigured.
  Accounts are loaded fresh in each unit of work, so no `Account` object is ever shared between threads.
* **`Transaction`** is a frozen dataclass.
  `completed()` and `failed(reason)` return a new object and allow only PENDING → COMPLETED/FAILED.
  Any other transition raises `InvalidStateError`.
  Because the original object is never changed, it is still PENDING if saving the new state fails, so it can then be marked FAILED.

## How an operation runs (`TransactionService._process`)

```
deposit / withdraw / transfer
  0. reject malformed amounts (not an int)        -> ValidationError, nothing stored
  1. unit of work #1: INSERT PENDING, COMMIT       -> the request is on record
  2. unit of work #2 (BEGIN IMMEDIATE):
       validators[type].validate(txn, accounts)   -> read-only checks
       strategies[type].execute(txn, accounts)    -> balance updates
       update_status(txn.completed())             -> guarded: WHERE status='PENDING'
       COMMIT                                     -> balances + COMPLETED together
  3a. TransactionError (business failure): #2 rolled back,
      unit of work #3 marks FAILED with the reason, log WARNING, re-raise
  3b. any other exception: #2 rolled back,
      unit of work #3 marks FAILED "internal error: <type>", log with traceback, re-raise
```

* **Atomicity** comes from step 2: everything in it commits together or not at all.
  A test makes a strategy crash after writing the debit and checks that the debit is rolled back.
* **Crash safety.** Committing PENDING first means a request that was interrupted is still visible as PENDING, rather than lost.
  See *Known limitations* below.
* **Failure recording.** If recording FAILED itself fails, that error is logged and the original exception is still the one raised.
* **Contextual logs.** Every completion and failure is logged with these fields:
  * `transaction_id`, `type` and `amount`;
  * `source_id` and `destination_id`;
  * `created_at` and `completed_at`/`failed_at`;
  * `reason`.

  Business failures are logged at WARNING. Unexpected errors are logged at ERROR with the traceback.

### Account creation (`create_account`)

A single unit of work inserts the account and, if there is an opening
balance, runs the normal DEPOSIT validators and strategy and inserts the
COMPLETED deposit record. Then it commits.

If anything fails, for example the opening balance is over the limit, nothing
is stored: no account and no transaction record. The error is logged with
the owner and the transaction fields, then re-raised. A regression test
covers this.

The opening deposit skips the separate PENDING commit because the whole
account creation is already a single atomic step.

## Patterns and principles

| Pattern | Where |
|---------|-------|
| Strategy | One `TransactionStrategy` per type in a plain `dict[TransactionType, strategy]`. The service never uses `if type == ...`. |
| Composable validation | Each rule is a class with `validate(txn, accounts)`. A `ValidationPipeline` runs rules in order, stops at the first failure, and is itself a rule, so pipelines nest. Pipelines are kept per type in a `dict`. |
| Repository | `AccountRepository` / `TransactionRepository` protocols. The SQLite classes run SQL on the unit of work's connection and never commit. |
| Unit of Work | `with db.unit_of_work() as uow: ...; uow.commit()`. Leaving the block without committing rolls back. |

* **SRP.** Rules validate, strategies change balances, repositories hold the SQL, the unit of work controls the database transaction, and the service puts them in order and logs.
* **OCP.** A new rule is a new class added to a pipeline. A new type is an enum value plus an entry in each dict. The service doesn't change, and tests add a rule this way.
* **DIP and DI.** The service receives a `uow_factory` (`Database.unit_of_work`) and, optionally, the strategy and validator dicts. Tests inject a crashing strategy and custom limits through these.
  The constructor refuses to start if any type is missing a strategy or a validator.
* **ISP.** Strategies and rules receive only the account repository, never the unit of work, so they cannot commit.

### Validation rules (`default_validators`)

| Type | Pipeline (cheap checks first, then account reads) |
|------|------|
| DEPOSIT | PositiveAmount → TransactionLimit → AccountExists → BalanceOverflow |
| WITHDRAWAL | PositiveAmount → TransactionLimit → AccountExists → SufficientBalance |
| TRANSFER | PositiveAmount → DistinctAccounts → TransactionLimit → AccountExists → SufficientBalance → BalanceOverflow |

**Limits.** `TransactionLimits` holds `min_amount`, `max_amount` and `per_type_max`, all in minor units.
The default maximum is `100_000 × 100` = 10,000,000 minor units (100,000.00).

**Read-only.** Rules only read accounts. They run inside the write lock, so the balance they check is the balance the strategy changes. That rules out a race between checking and acting.

## Thread safety and concurrency

1. **One connection per unit of work.** Each one is opened on entry and closed on exit. Nothing mutable is shared between threads; the service object holds only configuration.
2. **`BEGIN IMMEDIATE`** takes SQLite's single write lock at the start, so read-modify-write on balances is serialized and no update is lost.
   It also avoids the SQLite deadlock where two readers both try to upgrade to a writer.
3. **Busy timeout.** `sqlite3.connect(timeout=...)`, 5 s by default, makes waiting writers queue rather than fail at once.
4. **WAL mode.** Reads (`get_balance`, `get_history`) use a plain `BEGIN` and read a consistent snapshot without blocking writers or being blocked by them.

The concurrency tests use 8 threads and check three things:
* concurrent deposits lose no increments;
* concurrent withdrawals succeed exactly `balance // amount` times;
* random transfers keep the total amount of money unchanged. Every call leaves exactly one terminal record, and each balance equals what its COMPLETED records add up to.

## Storage (`database.py`)

* **`accounts`.** `balance INTEGER CHECK (typeof(balance)='integer' AND balance >= 0)`.
  The database refuses a negative balance even if the code were wrong.
* **`transactions`.**
  * Status values are limited to PENDING, COMPLETED and FAILED.
  * `failure_reason` must be present exactly when the status is FAILED.
  * A COMPLETED row must have `amount > 0`.
  * There are **no foreign keys to accounts**, so a request for an unknown account can still be stored as FAILED.
  * Type is not checked in SQL, so adding a type needs no schema change. The Python enum enforces it.
* **Triggers.** No row can be deleted, and a row can't be updated once it's COMPLETED or FAILED. The repository's `WHERE status='PENDING'` guard enforces the same rule in code.
* **Indexes.** `(source_id, created_at)` and `(destination_id, created_at)`. The history query `WHERE source_id=? OR destination_id=?` uses both; a test checks this with `EXPLAIN QUERY PLAN`.
* **Timestamps.** Fixed-width ISO-8601 UTC text, so sorting the text sorts by time. `rowid` breaks ties.

## Performance

`python benchmark.py 1000 8` on the development laptop (Windows, SSD):

| Operation | Throughput |
|-----------|-----------:|
| transfers, 1 thread | ~73 /s |
| transfers, 8 threads | ~79 /s |
| get_balance | ~700 /s |
| get_history (~80 rows) | ~480 /s |

* **Writes.** Each money movement makes two commits (PENDING, then COMPLETED), and SQLite writes each commit to disk before returning (`synchronous=FULL`). That disk write is what limits throughput.
  SQLite also allows one writer at a time, so extra threads add safety but not much write throughput.
* **Reads.** These are limited by opening a new connection per call.

## Scalability and trade-offs

| Option | Effect | Cost |
|--------|--------|------|
| `PRAGMA synchronous=NORMAL` with WAL | Several times faster writes | The last commits can be lost on power failure (the file is not corrupted). Not chosen for money. |
| Single-commit flow (skip committing PENDING first) | Halves write cost | A crash leaves no record of the request. |
| Connection per thread instead of per unit of work | Faster reads | More code to manage connection lifetimes. |
| PostgreSQL behind the same repository and unit-of-work interfaces | Many concurrent writers | Lock accounts in sorted id order with `SELECT … FOR UPDATE` to avoid deadlocks. Domain, rules, strategies and service are unchanged. |
| Sharding by account, async processing | Horizontal scale | Cross-shard transfers need a saga or outbox; out of scope. |

## Known limitations

* **PENDING records left by a crash.**
  * If the process dies after step 1 (PENDING committed) and before the FAILED or COMPLETED status is written, the row stays PENDING.
  * The same happens if writing the FAILED status itself fails. That case is logged.
  * The money is safe either way. Step 2 had either committed, in which case the row would already say COMPLETED, or it was rolled back, so the balances did not change.
  * Nothing cleans these rows up automatically. A PENDING row older than a few seconds means the operation was interrupted and its balance change did **not** happen.
  * A start-up sweep that marks such rows FAILED would be the fix. It is not implemented.
* **SQLite allows a single writer.**
  * `BEGIN IMMEDIATE` serializes all writes across threads. That is what makes balance updates safe, but write throughput stays at about one writer's speed however many threads there are (see Performance).
  * A writer that waits longer than the busy timeout (5 s by default) gets `sqlite3.OperationalError: database is locked`. The service treats it as an unexpected error: rolled back, logged, re-raised.
  * The design targets a single process on local disk. SQLite over network file systems is unsafe.
* **No idempotency.**
  * Every call creates a new transaction. If a client retries after a timeout or crash, the money may move twice.
  * Callers must check `get_history` before retrying, or a client request id with a UNIQUE constraint must be added. That is out of scope.

## Extending

* **New rule.** Write a class with `validate(txn, accounts)` that raises `ValidationError`, and add it to a pipeline.
* **New type** (e.g. FEE):
  1. Add `TransactionType.FEE`.
  2. Write a strategy class.
  3. Add `strategies[FEE]` and `validators[FEE]`.
  4. Add a service method that builds the `Transaction`.
