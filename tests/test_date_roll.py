from datetime import date, timedelta

import pytest

from cbs_eod.calendar import next_business_day
from cbs_eod.data import HOLIDAYS, START_DATE
from cbs_eod.runner import run_eod
from cbs_eod.steps import STEPS, accrue_interest, roll_date


def today(conn):
    with conn.transaction():
        return conn.execute("SELECT today FROM business_date").fetchone()[0]


def set_today(conn, day):
    with conn.transaction():
        conn.execute("UPDATE business_date SET today = %s", (day,))


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2026, 10, 1), date(2026, 10, 5)),  # Friday holiday joins the weekend
        (date(2026, 1, 23), date(2026, 1, 27)),  # Monday holiday after the weekend
        (date(2026, 8, 14), date(2026, 8, 17)),  # a holiday on a Saturday adds nothing
        (date(2026, 12, 31), date(2027, 1, 1)),  # year end
    ],
)
def test_holidays_are_skipped(day, expected):
    assert next_business_day(day, HOLIDAYS) == expected


def test_roll_uses_the_holiday_table(conn):
    set_today(conn, START_DATE)
    conn.execute("INSERT INTO holidays VALUES ('2026-02-02', 'Local holiday')")
    assert roll_date(conn, START_DATE) == 1
    assert today(conn) == date(2026, 2, 3)


def test_repeating_the_roll_does_not_skip_a_day(conn):
    assert roll_date(conn, START_DATE) == 1
    assert roll_date(conn, START_DATE) == 0
    assert today(conn) == date(2026, 2, 2)


def test_interest_covers_a_long_weekend(conn):
    thursday = date(2026, 10, 1)
    accrue_interest(conn, thursday)
    days = conn.execute(
        "SELECT DISTINCT accrual_date FROM interest_accruals ORDER BY 1"
    ).fetchall()
    assert days == [(thursday + timedelta(days=n),) for n in range(4)]


def test_consecutive_runs_accrue_every_calendar_day_once(conn):
    first = date(2026, 1, 19)
    set_today(conn, first)
    closed = []
    while today(conn) < date(2026, 2, 10):
        closed.append(run_eod(conn, STEPS).business_date)

    assert len(closed) == 15  # 16 weekdays, less Republic Day
    assert date(2026, 1, 26) not in closed
    days = conn.execute(
        "SELECT DISTINCT accrual_date FROM interest_accruals ORDER BY 1"
    ).fetchall()
    last = today(conn) - timedelta(days=1)
    assert days == [(first + timedelta(days=n),) for n in range((last - first).days + 1)]
