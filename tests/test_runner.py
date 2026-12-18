import psycopg
import pytest

from cbs_eod.data import START_DATE
from cbs_eod.db import connect
from cbs_eod.runner import EodAlreadyRunning, Step, StepFailed, run_eod


def credit(conn, business_date):
    """A step that is deliberately not idempotent, so a repeat would show."""
    return conn.execute(
        "UPDATE accounts SET balance = balance + 1 WHERE account_no = 100001"
    ).rowcount


def broken(conn, business_date):
    credit(conn, business_date)
    raise ValueError("disk full")


def balance(conn):
    with conn.transaction():
        return conn.execute("SELECT balance FROM accounts WHERE account_no = 100001").fetchone()[0]


def checkpoints(conn):
    with conn.transaction():
        return conn.execute(
            "SELECT step_name, status, attempts, rows_processed, error"
            " FROM eod_checkpoints ORDER BY started_at"
        ).fetchall()


def test_steps_run_in_order_and_are_recorded(conn):
    seen = []

    def note(name):
        return Step(name, lambda c, day: seen.append((name, day)) or 7)

    result = run_eod(conn, [note("first"), note("second")])

    assert seen == [("first", START_DATE), ("second", START_DATE)]
    assert result.business_date == START_DATE
    assert checkpoints(conn) == [
        ("first", "DONE", 1, 7, None),
        ("second", "DONE", 1, 7, None),
    ]


def test_failed_step_is_rolled_back_and_stops_the_run(conn):
    before = balance(conn)
    with pytest.raises(StepFailed, match="disk full"):
        run_eod(conn, [Step("a", credit), Step("b", broken), Step("c", credit)])

    assert balance(conn) == before + 1  # only step a; b was rolled back, c never ran
    assert checkpoints(conn) == [
        ("a", "DONE", 1, 1, None),
        ("b", "FAILED", 1, None, "ValueError: disk full"),
    ]


def test_restart_skips_finished_steps_and_repeats_the_failed_one(conn):
    before = balance(conn)
    with pytest.raises(StepFailed):
        run_eod(conn, [Step("a", credit), Step("b", broken)])
    result = run_eod(conn, [Step("a", credit), Step("b", credit)])

    assert [(s.name, s.skipped) for s in result.steps] == [("a", True), ("b", False)]
    assert balance(conn) == before + 2
    assert checkpoints(conn) == [("a", "DONE", 1, 1, None), ("b", "DONE", 2, 1, None)]


def test_lost_connection_leaves_running_and_can_be_restarted(conn):
    before = balance(conn)

    def killed(c, business_date):
        credit(c, business_date)
        conn.execute("SELECT pg_terminate_backend(%s)", (c.info.backend_pid,))
        conn.commit()
        c.execute("SELECT 1")

    with connect() as victim_conn:
        with pytest.raises(StepFailed) as failure:
            run_eod(victim_conn, [Step("a", killed)])
    assert isinstance(failure.value.__cause__, psycopg.OperationalError)
    assert checkpoints(conn) == [("a", "RUNNING", 1, None, None)]
    assert balance(conn) == before

    run_eod(conn, [Step("a", credit)])
    assert checkpoints(conn) == [("a", "DONE", 2, 1, None)]
    assert balance(conn) == before + 1


def test_second_run_is_refused_while_one_is_in_progress(conn):
    def start_another(c, business_date):
        with connect() as other, pytest.raises(EodAlreadyRunning):
            run_eod(other, [])
        return 0

    run_eod(conn, [Step("a", start_another)])
    with connect() as other:
        run_eod(other, [])  # the lock was released at the end


def test_open_transaction_is_refused(conn):
    conn.execute("SELECT 1")
    with pytest.raises(RuntimeError, match="no open transaction"):
        run_eod(conn, [])
