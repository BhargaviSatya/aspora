"""Runnable walkthrough: python demo.py"""

import logging
import tempfile
from pathlib import Path

from transaction_system import (
    Database,
    TransactionError,
    TransactionLimits,
    TransactionService,
    TransactionType,
    default_validators,
)


def money(minor_units: int) -> str:
    return f"{minor_units / 100:,.2f}"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(__file__).parent / "transactions.db")
        db.initialize()

        # Withdrawals capped at 500.00; everything else uses the 100,000.00 default.
        limits = TransactionLimits(per_type_max={TransactionType.WITHDRAWAL: 500_00})
        service = TransactionService(db.unit_of_work, validators=default_validators(limits))

        alice = service.create_account("Alice", 1_000_00).account_id
        bob = service.create_account("Bob").account_id

        service.deposit(bob, 250_00)
        service.withdraw(alice, 200_00)
        service.transfer(alice, bob, 300_00)

        for label, attempt in [
            ("overdraw Bob", lambda: service.transfer(bob, alice, 10_000_00)),
            ("withdraw over the 500.00 cap", lambda: service.withdraw(alice, 600_00)),
            ("transfer to unknown account", lambda: service.transfer(alice, "ghost", 1_00)),
        ]:
            try:
                attempt()
            except TransactionError as exc:
                print(f"  rejected ({label}): {exc}")

        print()
        for name, account_id in [("Alice", alice), ("Bob", bob)]:
            print(f"{name}: balance {money(service.get_balance(account_id))}")
            for t in service.get_history(account_id):
                reason = f"  ({t.failure_reason})" if t.failure_reason else ""
                print(f"    {t.status.value:<9} {t.type.value:<10} {money(t.amount):>10}{reason}")


if __name__ == "__main__":
    main()
