from datetime import date
from decimal import Decimal

import pytest

from cbs_eod.calendar import next_business_day
from cbs_eod.data import START_DATE
from cbs_eod.runner import run_eod
from cbs_eod.steps import STEPS, accrue_interest

THURSDAY = date(2026, 1, 29)


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2026, 1, 29), date(2026, 1, 30)),  # Thursday to Friday
        (date(2026, 1, 30), date(2026, 2, 2)),  # Friday to Monday, across a month end
        (date(2026, 1, 31), date(2026, 2, 2)),  # from inside the weekend
    ],
)
def test_next_business_day(day, expected):
    assert next_business_day(day) == expected


def set_account(conn, **values):
    for column, value in values.items():
        conn.execute(f"UPDATE accounts SET {column} = %s WHERE account_no = 100001", (value,))


def accruals(conn):
    return conn.execute(
        "SELECT accrual_date, balance, annual_rate, amount FROM interest_accruals"
        " WHERE account_no = 100001 ORDER BY accrual_date"
    ).fetchall()


def test_amount_is_one_day_of_simple_interest(conn):
    set_account(conn, status="ACTIVE", balance=Decimal("100000"), annual_rate=Decimal("2.75"))
    accrue_interest(conn, THURSDAY)
    # 100000 x 2.75% / 365 = 7.5342465...
    assert accruals(conn) == [
        (THURSDAY, Decimal("100000.00"), Decimal("2.75"), Decimal("7.534247"))
    ]


def test_friday_covers_the_weekend(conn):
    set_account(conn, status="ACTIVE", balance=1000, annual_rate=Decimal("2.75"))
    accrue_interest(conn, START_DATE)
    assert [row[0] for row in accruals(conn)] == [
        date(2026, 1, 30), date(2026, 1, 31), date(2026, 2, 1),
    ]


@pytest.mark.parametrize(
    "values, expected_rows",
    [
        ({"status": "DORMANT", "balance": 1000, "annual_rate": 3}, 1),
        ({"status": "CLOSED", "balance": 1000, "annual_rate": 3}, 0),
        ({"status": "ACTIVE", "balance": 1000, "annual_rate": 0}, 0),
        ({"status": "ACTIVE", "balance": 0, "annual_rate": 3}, 0),
    ],
    ids=["dormant earns", "closed", "current account", "zero balance"],
)
def test_which_accounts_earn(conn, values, expected_rows):
    set_account(conn, **values)
    accrue_interest(conn, THURSDAY)
    assert len(accruals(conn)) == expected_rows


def test_second_attempt_adds_nothing_and_changes_nothing(conn):
    set_account(conn, status="ACTIVE", balance=1000, annual_rate=3)
    assert accrue_interest(conn, THURSDAY) > 0
    first = accruals(conn)
    set_account(conn, balance=999999)
    assert accrue_interest(conn, THURSDAY) == 0
    assert accruals(conn) == first


def test_runs_as_an_eod_step(conn):
    result = run_eod(conn, STEPS)
    step = next(s for s in result.steps if s.name == "interest_accrual")
    count = conn.execute("SELECT count(*) FROM interest_accruals").fetchone()[0]
    assert step.rows_processed == count > 0
