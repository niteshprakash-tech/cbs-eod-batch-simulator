"""The EOD steps, in run order."""

from datetime import date
from decimal import Decimal

import psycopg

from cbs_eod.calendar import next_business_day
from cbs_eod.runner import Step


def sweep_standing_instructions(conn: psycopg.Connection, business_date: date) -> int:
    """Try every instruction that is due, once, and move it to next month.

    "Due" includes earlier dates: an instruction that falls on a closed day is
    run at the next EOD. They go one at a time in si_id order, because a credit
    from one can fund the next.

    A failed instruction is recorded with its reason and not retried until next
    month. It does not stop the run: one customer's empty account is a normal
    outcome, not a batch error.
    """
    due = conn.execute(
        """
        SELECT si_id, from_account, to_account, amount, next_run_date
        FROM standing_instructions
        WHERE active AND next_run_date <= %s
        ORDER BY si_id
        FOR UPDATE
        """,
        (business_date,),
    ).fetchall()

    for si_id, payer, payee, amount, due_date in due:
        outcome = _sweep_outcome(conn, payer, payee, amount)
        if outcome == "PAID":
            reference = f"SI-{si_id}-{due_date:%Y%m%d}"
            _post(conn, payer, business_date, "D", amount, f"SI to {payee}", reference)
            _post(conn, payee, business_date, "C", amount, f"SI from {payer}", reference)
        conn.execute(
            "INSERT INTO si_executions (si_id, due_date, business_date, amount, outcome)"
            " VALUES (%s, %s, %s, %s, %s)",
            (si_id, due_date, business_date, amount, outcome),
        )
        # Counted from the due date, not from today, so a weekend does not
        # shift the day. Days stop at 28, so every month has one.
        conn.execute(
            "UPDATE standing_instructions"
            " SET next_run_date = (next_run_date + interval '1 month')::date WHERE si_id = %s",
            (si_id,),
        )
    return len(due)


def _sweep_outcome(conn: psycopg.Connection, payer: int, payee: int, amount: Decimal) -> str:
    """Lock both accounts and decide whether the transfer can go through."""
    rows = conn.execute(
        "SELECT account_no, status, balance FROM accounts"
        " WHERE account_no IN (%s, %s) ORDER BY account_no FOR UPDATE",
        (payer, payee),
    ).fetchall()
    accounts = {account_no: (status, balance) for account_no, status, balance in rows}
    payer_status, payer_balance = accounts[payer]
    if payer_status != "ACTIVE":
        return "PAYER_NOT_ACTIVE"
    if accounts[payee][0] == "CLOSED":  # a dormant account may still receive money
        return "PAYEE_CLOSED"
    if payer_balance < amount:
        return "INSUFFICIENT_FUNDS"
    return "PAID"


def _post(
    conn: psycopg.Connection,
    account_no: int,
    value_date: date,
    direction: str,
    amount: Decimal,
    narration: str,
    reference: str,
) -> None:
    """Write one leg of a transfer and move the balance with it."""
    conn.execute(
        "INSERT INTO transactions (account_no, value_date, direction, amount, initiated_by,"
        " narration, reference) VALUES (%s, %s, %s, %s, 'SYSTEM', %s, %s)",
        (account_no, value_date, direction, amount, narration, f"{reference}-{direction}"),
    )
    conn.execute(
        "UPDATE accounts SET balance = balance + %s WHERE account_no = %s",
        (amount if direction == "C" else -amount, account_no),
    )


def accrue_interest(conn: psycopg.Connection, business_date: date) -> int:
    """Accrue one day's interest per account for every calendar day being closed.

    Interest is earned on holidays too, but there is no EOD on those days. So
    Friday's run also writes Saturday and Sunday, on Friday's closing balance,
    which cannot change before the next working day opens.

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
        (business_date, _next_open_day(conn, business_date)),
    ).rowcount


def mark_dormant(conn: psycopg.Connection, business_date: date) -> int:
    """Mark accounts with no customer transaction for over two years.

    Only last_customer_txn_on counts. Sweeps are posted by the system and do not
    move it, so in this model an instruction alone does not keep an account
    active. Only ACTIVE accounts are touched, so a repeat finds nothing to do.
    """
    return conn.execute(
        """
        UPDATE accounts SET status = 'DORMANT'
        WHERE status = 'ACTIVE'
          AND last_customer_txn_on < (%s::date - interval '2 years')::date
        """,
        (business_date,),
    ).rowcount


def roll_date(conn: psycopg.Connection, business_date: date) -> int:
    """Close the day and open the next working one (EOD to BOD).

    The WHERE clause names the day being closed, so a repeat for the same day
    changes nothing; "today + 1" without it would skip a day.
    """
    return conn.execute(
        "UPDATE business_date SET today = %s WHERE today = %s",
        (_next_open_day(conn, business_date), business_date),
    ).rowcount


def _next_open_day(conn: psycopg.Connection, business_date: date) -> date:
    """Interest and the date roll both use this, so they agree on the closed days."""
    rows = conn.execute(
        "SELECT holiday_date FROM holidays WHERE holiday_date > %s", (business_date,)
    )
    return next_business_day(business_date, {day for (day,) in rows})


# The date roll must stay last: after it, the day can no longer be worked on.
STEPS = [
    Step("standing_instructions", sweep_standing_instructions),
    Step("interest_accrual", accrue_interest),
    Step("dormancy", mark_dormant),
    Step("date_roll", roll_date),
]
