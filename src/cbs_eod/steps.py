"""The EOD steps, in run order."""

from datetime import date

import psycopg

from cbs_eod.calendar import next_business_day
from cbs_eod.runner import Step


def accrue_interest(conn: psycopg.Connection, business_date: date) -> int:
    """Accrue one day's interest per account for every calendar day being closed.

    Interest is earned on holidays too, but there is no EOD on those days. So
    Friday's run also writes Saturday and Sunday, on Friday's closing balance,
    which cannot change before Monday opens.

    Dormant accounts keep earning; only closed ones do not. The balance and
    rate are stored with the accrual so the figure can be explained later.
    """
    return conn.execute(
        """
        INSERT INTO interest_accruals (account_no, accrual_date, balance, annual_rate, amount)
        SELECT a.account_no, d::date, a.balance, a.annual_rate,
               round(a.balance * a.annual_rate / 100 / 365, 6)
        FROM accounts a
        CROSS JOIN generate_series(%s::timestamp, %s::timestamp - interval '1 day',
                                   interval '1 day') AS d
        WHERE a.status <> 'CLOSED' AND a.balance > 0 AND a.annual_rate > 0
        ON CONFLICT (account_no, accrual_date) DO NOTHING
        """,
        (business_date, next_business_day(business_date)),
    ).rowcount


STEPS = [
    Step("interest_accrual", accrue_interest),
]
