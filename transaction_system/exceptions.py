"""Domain exceptions.

``TransactionError`` and its subclasses are *business* failures: the service
records the transaction as FAILED and re-raises them to the caller.
Anything else is treated as an unexpected (internal) error.
"""


class TransactionError(Exception):
    """Base class for business-rule failures."""


class ValidationError(TransactionError):
    """Input or policy check failed (bad amount, limit exceeded, ...)."""


class AccountNotFoundError(TransactionError):
    def __init__(self, account_id: str) -> None:
        super().__init__(f"Account not found: {account_id}")
        self.account_id = account_id


class InsufficientFundsError(TransactionError):
    def __init__(self, account_id: str, balance: int, amount: int) -> None:
        super().__init__(f"Insufficient funds in {account_id}: balance={balance}, amount={amount}")
        self.account_id = account_id
        self.balance = balance
        self.amount = amount


class InvalidStateError(Exception):
    """Illegal lifecycle transition (e.g. COMPLETED -> FAILED).

    A programming error, not a business failure, so it does not extend
    TransactionError.
    """
