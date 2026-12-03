# Requirements — Transaction Management System

Python 3.10+, standard library only, SQLite for storage, pytest for tests.
A library with a demo script; no HTTP API or UI.

## Functional

| ID | Requirement |
|----|-------------|
| FR-1 | Create an account with an owner and an optional opening balance (≥ 0). The opening balance is recorded as a deposit. The account and its opening deposit are created atomically: if the deposit fails, no account is created. |
| FR-2 | Deposit a positive amount into an account. |
| FR-3 | Withdraw a positive amount. Balances never go negative. |
| FR-4 | Transfer between two different accounts atomically: both balances change or neither does. |
| FR-5 | Retrieve an account's current balance. |
| FR-6 | Retrieve an account's transaction history (all statuses, newest first). |
| FR-7 | Configurable limits: a minimum amount, a default maximum of 100,000 currency units, and per-type maximums. |
| FR-8 | Lifecycle: every transaction starts PENDING and ends COMPLETED or FAILED. Terminal states are final. FAILED records store a reason. |
| FR-9 | Failed requests are recorded, including ones that name accounts that don't exist. |
| FR-10 | Business failures raise specific exceptions: validation, account not found, insufficient funds. |
| FR-11 | New transaction types and validation rules can be added without changing the service. |

## Non-functional

| ID | Requirement |
|----|-------------|
| NFR-1 | Money is stored as integer minor units (e.g. cents). Floats and booleans are rejected. |
| NFR-2 | Atomicity: an operation's balance changes and its COMPLETED status are committed together. Any failure rolls back. |
| NFR-3 | Thread safety: concurrent operations never lose updates or overdraw. |
| NFR-4 | Error logging: business failures are logged as warnings; unexpected errors are logged with a traceback. |
| NFR-5 | Performance: indexed lookups and history queries, with a benchmark script. |
| NFR-6 | Scalability: storage sits behind interfaces, so SQLite can be replaced without touching business logic. |
| NFR-7 | Maintainability: Strategy, Repository, Unit of Work and composable validation; SOLID and dependency injection. |

## Assumptions and out of scope

* Single currency; overdrafts are not allowed; callers are trusted (no authentication).
* Out of scope: reversals/refunds, idempotency keys, pagination, multi-process deployment.
