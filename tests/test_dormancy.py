from datetime import date

import pytest

from cbs_eod.data import START_DATE
from cbs_eod.runner import run_eod
from cbs_eod.steps import STEPS, mark_dormant


def set_account(conn, status, last_customer_txn_on):
    conn.execute(
        "UPDATE accounts SET status = %s, opened_on = '2015-01-01', last_customer_txn_on = %s"
        " WHERE account_no = 100001",
        (status, last_customer_txn_on),
    )


def status(conn):
    return conn.execute("SELECT status FROM accounts WHERE account_no = 100001").fetchone()[0]


@pytest.mark.parametrize(
    "business_date, last_customer_txn_on, expected",
    [
        (date(2026, 1, 30), date(2024, 1, 29), "DORMANT"),
        (date(2026, 1, 30), date(2024, 1, 30), "ACTIVE"),  # exactly two years is not "over"
        (date(2028, 2, 29), date(2026, 2, 28), "ACTIVE"),  # leap day counts back to 28 Feb
        (date(2028, 2, 29), date(2026, 2, 27), "DORMANT"),
    ],
)
def test_two_year_boundary(conn, business_date, last_customer_txn_on, expected):
    set_account(conn, "ACTIVE", last_customer_txn_on)
    mark_dormant(conn, business_date)
    assert status(conn) == expected


def test_closed_account_stays_closed(conn):
    set_account(conn, "CLOSED", date(2020, 1, 1))
    mark_dormant(conn, START_DATE)
    assert status(conn) == "CLOSED"


def test_second_attempt_finds_nothing(conn):
    assert mark_dormant(conn, START_DATE) > 0
    assert mark_dormant(conn, START_DATE) == 0


def test_runs_as_an_eod_step(conn, bank):
    expected = sum(
        a.status == "ACTIVE" and a.last_customer_txn_on < date(2024, 1, 30) for a in bank.accounts
    )
    result = run_eod(conn, STEPS)
    step = next(s for s in result.steps if s.name == "dormancy")
    assert step.rows_processed == expected > 0
