"""Working days of the bank: every weekday that is not a listed holiday."""

from collections.abc import Collection
from datetime import date, timedelta

SATURDAY = 5


def next_business_day(day: date, holidays: Collection[date] = ()) -> date:
    """The first working day after this one."""
    day += timedelta(days=1)
    while day.weekday() >= SATURDAY or day in holidays:
        day += timedelta(days=1)
    return day
