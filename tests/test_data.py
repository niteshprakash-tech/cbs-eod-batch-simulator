from datetime import date, timedelta
from decimal import Decimal

import pytest

from cbs_eod.data import START_DATE, _next_on_day, generate


def test_same_seed_gives_same_bank(bank):
    assert generate(accounts=200) == bank
    assert generate(accounts=200, seed=1) != bank


def test_data_contains_work_for_every_eod_step(bank):
    two_years_ago = START_DATE - timedelta(days=731)
    open_accounts = [a for a in bank.accounts if a.status == "ACTIVE"]
    balances = {a.account_no: a.balance for a in bank.accounts}

    assert any(a.annual_rate > 0 and a.balance > 0 for a in open_accounts)
    assert any(a.last_customer_txn_on < two_years_ago for a in open_accounts)
    assert any(s.amount > balances[s.from_account] for s in bank.standing_instructions)
    assert any(s.amount <= balances[s.from_account] for s in bank.standing_instructions)


def test_standing_instructions_use_open_accounts_only(bank):
    closed = {a.account_no for a in bank.accounts if a.status == "CLOSED"}
    assert closed
    for s in bank.standing_instructions:
        assert not {s.from_account, s.to_account} & closed


def test_closed_accounts_have_zero_balance(bank):
    assert all(a.balance == Decimal(0) for a in bank.accounts if a.status == "CLOSED")


@pytest.mark.parametrize(
    "day, today, expected",
    [
        (15, date(2026, 1, 10), date(2026, 1, 15)),
        (10, date(2026, 1, 10), date(2026, 1, 10)),
        (28, date(2026, 1, 30), date(2026, 2, 28)),
        (5, date(2026, 12, 18), date(2027, 1, 5)),
    ],
)
def test_next_on_day(day, today, expected):
    assert _next_on_day(day, today) == expected
