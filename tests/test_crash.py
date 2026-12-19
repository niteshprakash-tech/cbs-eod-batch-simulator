"""Kill the EOD part-way, restart it, and compare with a run that never crashed."""

import signal
import subprocess
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from cbs_eod.data import generate, load
from cbs_eod.db import connect
from cbs_eod.runner import EOD_LOCK, WrongBusinessDate, run_eod
from cbs_eod.steps import STEPS

CHILD = Path(__file__).with_name("crashing_eod.py")
DAY = date(2026, 10, 1)  # a Thursday before a holiday: four days of interest
NEXT_DAY = date(2026, 10, 5)
STEP_NAMES = [s.name for s in STEPS]

CRASHES = [
    (name, point) for name in STEP_NAMES for point in ("before", "uncommitted", "committed")
] + [("standing_instructions", "between_legs")]

# txn_id is left out: a rolled-back insert uses up identity numbers, so gaps are
# normal. Attempts and times of the checkpoints differ by design.
FINAL_STATE = {
    "business_date": "SELECT today FROM business_date",
    "accounts": "SELECT * FROM accounts ORDER BY account_no",
    "transactions": "SELECT account_no, value_date, direction, amount, initiated_by, narration,"
    " reference FROM transactions ORDER BY reference",
    "interest_accruals": "SELECT * FROM interest_accruals ORDER BY account_no, accrual_date",
    "standing_instructions": "SELECT * FROM standing_instructions ORDER BY si_id",
    "si_executions": "SELECT * FROM si_executions ORDER BY si_id, due_date",
    "eod_checkpoints": "SELECT business_date, step_name, status, rows_processed"
    " FROM eod_checkpoints ORDER BY business_date, step_name",
}


def state(conn):
    with conn.transaction():
        return {table: conn.execute(sql).fetchall() for table, sql in FINAL_STATE.items()}


@pytest.fixture(scope="module")
def busy_bank():
    """A bank where every standing instruction is due on the day that crashes."""
    data = generate(accounts=200, today=DAY)
    data.standing_instructions = [
        replace(s, next_run_date=DAY) for s in data.standing_instructions
    ]
    return data


@pytest.fixture
def uninterrupted(conn, busy_bank):
    """The final state of two EODs with no crash; the bank is then loaded again."""
    load(conn, busy_bank)
    conn.commit()
    for day in (DAY, NEXT_DAY):
        run_eod(conn, STEPS, day)
    expected = state(conn)
    load(conn, busy_bank)
    conn.commit()
    return expected


def crash(conn, step_name, point):
    child = subprocess.run(
        [sys.executable, str(CHILD), DAY.isoformat(), step_name, point],
        capture_output=True, text=True, timeout=60,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr
    # The server notices the dead client a moment later and then frees its lock.
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with conn.transaction():
            held = conn.execute(
                "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND objid = %s", (EOD_LOCK,)
            ).fetchone()
        if not held:
            return
        time.sleep(0.02)
    pytest.fail("the lock of the killed run was not released")


def checkpoint_status(conn):
    with conn.transaction():
        return dict(conn.execute(
            "SELECT step_name, status FROM eod_checkpoints WHERE business_date = %s", (DAY,)
        ).fetchall())


@pytest.mark.parametrize("step_name, point", CRASHES)
def test_restart_gives_the_same_result_as_no_crash(conn, uninterrupted, step_name, point):
    crash(conn, step_name, point)

    finished = STEP_NAMES[: STEP_NAMES.index(step_name) + (point == "committed")]
    expected_status = dict.fromkeys(finished, "DONE")
    if point != "committed":
        expected_status[step_name] = "RUNNING"
    assert checkpoint_status(conn) == expected_status

    restarted = run_eod(conn, STEPS, DAY)
    assert [s.name for s in restarted.steps if s.skipped] == finished

    run_eod(conn, STEPS, NEXT_DAY)
    assert state(conn) == uninterrupted


def test_the_compared_day_has_work_in_every_step(uninterrupted):
    rows = {name: n for day, name, _, n in uninterrupted["eod_checkpoints"] if day == DAY}
    assert set(rows) == set(STEP_NAMES)
    assert all(n > 0 for n in rows.values())
    outcomes = [row[-1] for row in uninterrupted["si_executions"]]
    assert outcomes.count("PAID") >= 3
    assert "INSUFFICIENT_FUNDS" in outcomes


def test_two_crashes_in_one_day(conn, uninterrupted):
    crash(conn, "standing_instructions", "between_legs")
    crash(conn, "interest_accrual", "uncommitted")
    run_eod(conn, STEPS, DAY)
    run_eod(conn, STEPS, NEXT_DAY)
    assert state(conn) == uninterrupted


@pytest.mark.parametrize("wrong_day", [date(2026, 9, 30), NEXT_DAY])
def test_a_date_the_bank_is_not_on_is_refused(conn, uninterrupted, wrong_day):
    before = state(conn)
    with pytest.raises(WrongBusinessDate, match="the bank is on 2026-10-01"):
        run_eod(conn, STEPS, wrong_day)
    assert state(conn) == before
