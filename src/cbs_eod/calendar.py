"""Working days of the bank. Only weekends are closed for now."""

from datetime import date, timedelta

SATURDAY = 5


def next_business_day(day: date) -> date:
    """The first working day after this one."""
    day += timedelta(days=1)
    while day.weekday() >= SATURDAY:
        day += timedelta(days=1)
    return day
