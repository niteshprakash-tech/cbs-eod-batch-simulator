from datetime import date
from decimal import Decimal

import pytest

from cbs_eod.runner import Step, StepFailed, run_eod
from cbs_eod.steps import STEPS, sweep_standing_instructions

MONDAY = date(2026, 2, 2)
A, B, C = 100001, 100002, 100003


@pytest.fixture
def three_accounts(conn):
    """Accounts A, B and C hold 1000, 0 and 0, and no instruction exists yet."""
    conn.execute("DELETE FROM standing_instructions")
    conn.execute(
        "UPDATE accounts SET status = 'ACTIVE', balance = 0 WHERE account_no IN (%s, %s, %s)",
        (A, B, C),
    )
    conn.execute("UPDATE accounts SET balance = 1000 WHERE account_no = %s", (A,))
    return conn


def instruct(conn, si_id, payer, payee, amount, due=MONDAY, active=True):
    conn.execute(
        "INSERT INTO standing_instructions VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (si_id, payer, payee, amount, due.day, due, active),
    )


def balances(conn):
    rows = conn.execute(
        "SELECT balance FROM accounts WHERE account_no IN (%s, %s, %s) ORDER BY account_no",
        (A, B, C),
    ).fetchall()
    return [int(row[0]) for row in rows]


def outcomes(conn):
    return conn.execute("SELECT si_id, outcome FROM si_executions ORDER BY si_id").fetchall()


def next_run(conn, si_id=1):
    return conn.execute(
        "SELECT next_run_date FROM standing_instructions WHERE si_id = %s", (si_id,)
    ).fetchone()[0]


def postings(conn):
    return conn.execute(
        "SELECT account_no, value_date, direction, amount, reference FROM transactions"
        " WHERE initiated_by = 'SYSTEM' ORDER BY txn_id"
    ).fetchall()


def test_paid_instruction_posts_both_legs(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 300)
    assert sweep_standing_instructions(conn, MONDAY) == 1

    assert balances(conn) == [700, 300, 0]
    assert postings(conn) == [
        (A, MONDAY, "D", Decimal("300.00"), "SI-1-20260202-D"),
        (B, MONDAY, "C", Decimal("300.00"), "SI-1-20260202-C"),
    ]
    assert outcomes(conn) == [(1, "PAID")]
    assert next_run(conn) == date(2026, 3, 2)


def test_insufficient_funds_posts_nothing_and_waits_for_next_month(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, Decimal("1000.01"))
    instruct(conn, 2, A, C, 1000)  # the exact balance is enough
    assert sweep_standing_instructions(conn, MONDAY) == 2

    assert outcomes(conn) == [(1, "INSUFFICIENT_FUNDS"), (2, "PAID")]
    assert balances(conn) == [0, 0, 1000]
    assert next_run(conn) == date(2026, 3, 2)


def test_credit_from_one_instruction_can_fund_the_next(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 500)
    instruct(conn, 2, B, C, 400)
    sweep_standing_instructions(conn, MONDAY)
    assert balances(conn) == [500, 100, 400]


@pytest.mark.parametrize(
    "account, status, expected",
    [
        (A, "DORMANT", "PAYER_NOT_ACTIVE"),
        (A, "CLOSED", "PAYER_NOT_ACTIVE"),
        (B, "CLOSED", "PAYEE_CLOSED"),
        (B, "DORMANT", "PAID"),
    ],
)
def test_account_status_decides(three_accounts, account, status, expected):
    conn = three_accounts
    instruct(conn, 1, A, B, 300)
    conn.execute("UPDATE accounts SET status = %s WHERE account_no = %s", (status, account))
    sweep_standing_instructions(conn, MONDAY)
    assert outcomes(conn) == [(1, expected)]
    assert balances(conn) == ([700, 300, 0] if expected == "PAID" else [1000, 0, 0])


def test_weekend_due_date_runs_on_monday_and_keeps_its_day(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 300, due=date(2026, 2, 1))  # a Sunday
    sweep_standing_instructions(conn, MONDAY)
    assert conn.execute("SELECT due_date, business_date FROM si_executions").fetchall() == [
        (date(2026, 2, 1), MONDAY)
    ]
    assert next_run(conn) == date(2026, 3, 1)


def test_future_and_inactive_instructions_are_left_alone(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 300, due=date(2026, 2, 3))
    instruct(conn, 2, A, B, 300, active=False)
    assert sweep_standing_instructions(conn, MONDAY) == 0
    assert balances(conn) == [1000, 0, 0]


def test_second_attempt_moves_no_money(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 300)
    sweep_standing_instructions(conn, MONDAY)
    assert sweep_standing_instructions(conn, MONDAY) == 0
    assert balances(conn) == [700, 300, 0]


def test_failure_after_the_sweep_undoes_all_of_it(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 300)
    conn.execute("UPDATE business_date SET today = %s", (MONDAY,))
    conn.commit()

    def sweep_then_fail(c, day):
        sweep_standing_instructions(c, day)
        raise OSError("out of disk")

    with pytest.raises(StepFailed):
        run_eod(conn, [Step("standing_instructions", sweep_then_fail)])
    assert balances(conn) == [1000, 0, 0]
    assert outcomes(conn) == []
    conn.commit()

    run_eod(conn, STEPS)
    assert balances(conn) == [700, 300, 0]
    assert len(postings(conn)) == 2


def test_whole_bank_keeps_its_total_and_agrees_with_its_ledger(conn):
    def total():
        return conn.execute("SELECT sum(balance) FROM accounts").fetchone()[0]

    before = total()
    sweep_standing_instructions(conn, date(2026, 2, 27))
    assert {"PAID", "INSUFFICIENT_FUNDS"} <= {outcome for _, outcome in outcomes(conn)}
    assert total() == before
    assert conn.execute(
        """
        SELECT a.account_no FROM accounts a JOIN transactions t USING (account_no)
        GROUP BY a.account_no, a.balance
        HAVING a.balance <> sum(CASE t.direction WHEN 'C' THEN t.amount ELSE -t.amount END)
        """
    ).fetchall() == []


def test_interest_is_earned_on_the_balance_after_the_sweep(three_accounts):
    conn = three_accounts
    instruct(conn, 1, A, B, 300)
    conn.execute("UPDATE accounts SET annual_rate = 2.75 WHERE account_no = %s", (A,))
    conn.execute("UPDATE business_date SET today = %s", (MONDAY,))
    conn.commit()
    run_eod(conn, STEPS)
    assert conn.execute(
        "SELECT balance FROM interest_accruals WHERE account_no = %s", (A,)
    ).fetchall() == [(Decimal("700.00"),)]
