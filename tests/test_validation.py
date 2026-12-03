import pytest

from transaction_system import (
    Account,
    AccountNotFoundError,
    InsufficientFundsError,
    Transaction,
    TransactionLimits,
    TransactionType,
    ValidationError,
    ValidationPipeline,
)
from transaction_system.validation import (
    DEFAULT_MAX_AMOUNT,
    AccountExistsRule,
    BalanceOverflowRule,
    DistinctAccountsRule,
    PositiveAmountRule,
    SufficientBalanceRule,
    TransactionLimitRule,
    default_validators,
)


class DictAccounts:
    """Minimal read-only stand-in for AccountRepository."""

    def __init__(self, *accounts):
        self._accounts = {a.account_id: a for a in accounts}

    def get(self, account_id):
        if account_id not in self._accounts:
            raise AccountNotFoundError(account_id)
        return self._accounts[account_id]


@pytest.fixture
def accounts():
    return DictAccounts(Account("a", "Alice", 100), Account("b", "Bob", 50))


def deposit(amount=10, dst="a"):
    return Transaction(TransactionType.DEPOSIT, amount, destination_id=dst)


def withdraw(amount=10, src="a"):
    return Transaction(TransactionType.WITHDRAWAL, amount, source_id=src)


def transfer(amount=10, src="a", dst="b"):
    return Transaction(TransactionType.TRANSFER, amount, source_id=src, destination_id=dst)


@pytest.mark.parametrize("amount", [0, -5])
def test_positive_amount_rule(accounts, amount):
    with pytest.raises(ValidationError):
        PositiveAmountRule().validate(deposit(amount), accounts)
    PositiveAmountRule().validate(deposit(1), accounts)


def test_distinct_accounts_rule(accounts):
    DistinctAccountsRule().validate(transfer(), accounts)
    with pytest.raises(ValidationError):
        DistinctAccountsRule().validate(transfer(dst="a"), accounts)


def test_default_limit_is_100k_units_in_minor_units(accounts):
    assert DEFAULT_MAX_AMOUNT == 10_000_000
    rule = TransactionLimitRule(TransactionLimits())
    rule.validate(deposit(10_000_000), accounts)
    with pytest.raises(ValidationError):
        rule.validate(deposit(10_000_001), accounts)


def test_per_type_limit_and_minimum(accounts):
    rule = TransactionLimitRule(
        TransactionLimits(min_amount=5, max_amount=1000, per_type_max={TransactionType.WITHDRAWAL: 100})
    )
    rule.validate(deposit(1000), accounts)
    rule.validate(withdraw(100), accounts)
    with pytest.raises(ValidationError):
        rule.validate(withdraw(101), accounts)
    with pytest.raises(ValidationError):
        rule.validate(deposit(4), accounts)


@pytest.mark.parametrize("kwargs", [{"min_amount": 0}, {"min_amount": 10, "max_amount": 5}])
def test_inconsistent_limits_rejected(kwargs):
    with pytest.raises(ValueError):
        TransactionLimits(**kwargs)


@pytest.mark.parametrize("txn", [deposit(dst="x"), withdraw(src="x"), transfer(dst="x"), transfer(src="x")])
def test_account_exists_rule(accounts, txn):
    with pytest.raises(AccountNotFoundError):
        AccountExistsRule().validate(txn, accounts)


def test_sufficient_balance_rule(accounts):
    SufficientBalanceRule().validate(withdraw(100), accounts)  # exact balance is fine
    with pytest.raises(InsufficientFundsError):
        SufficientBalanceRule().validate(transfer(101), accounts)


def test_balance_overflow_rule(accounts):
    rule = BalanceOverflowRule(max_balance=150)
    rule.validate(deposit(50), accounts)  # reaches exactly 150
    with pytest.raises(ValidationError):
        rule.validate(deposit(51), accounts)


def test_pipeline_runs_in_order_and_stops_at_first_failure(accounts):
    calls = []

    class Record:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail

        def validate(self, txn, accounts):
            calls.append(self.name)
            if self.fail:
                raise ValidationError(self.name)

    pipeline = ValidationPipeline(Record("1"), ValidationPipeline(Record("2"), Record("3", fail=True)), Record("4"))
    with pytest.raises(ValidationError, match="3"):
        pipeline.validate(deposit(), accounts)
    assert calls == ["1", "2", "3"]


def test_default_validators_cover_every_type():
    validators = default_validators()
    assert set(validators) == set(TransactionType)
    names = [type(rule).__name__ for rule in validators[TransactionType.TRANSFER].rules]
    assert names == [
        "PositiveAmountRule", "DistinctAccountsRule", "TransactionLimitRule",
        "AccountExistsRule", "SufficientBalanceRule", "BalanceOverflowRule",
    ]


def test_validators_do_not_modify_accounts(accounts):
    for txn in (deposit(), withdraw(), transfer()):
        default_validators()[txn.type].validate(txn, accounts)
    assert (accounts.get("a").balance, accounts.get("b").balance) == (100, 50)
