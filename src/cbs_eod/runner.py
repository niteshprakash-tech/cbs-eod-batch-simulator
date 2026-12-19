"""Runs the EOD steps in order and records each one in eod_checkpoints.

For every step there are two commits:

1. the checkpoint is set to RUNNING, so an attempt is visible even if the
   process dies in the middle of it;
2. the step's own changes and the DONE mark are committed together, so a step
   can never be marked done without its work, or the other way round.

A restart skips the DONE steps and repeats the one left RUNNING or FAILED.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

import psycopg
from psycopg.pq import TransactionStatus

# Any fixed number will do; every EOD run must ask for the same one.
EOD_LOCK = 20260130


@dataclass(frozen=True)
class Step:
    """A named piece of work that returns the number of rows it processed.

    The function must not commit: the runner does that, with the checkpoint.
    """

    name: str
    run: Callable[[psycopg.Connection, date], int]


@dataclass(frozen=True)
class StepResult:
    name: str
    skipped: bool
    rows_processed: int


@dataclass(frozen=True)
class RunResult:
    business_date: date
    steps: list[StepResult]


class StepFailed(Exception):
    """A step raised an error; its changes were rolled back."""


class EodAlreadyRunning(Exception):
    """Another session holds the EOD lock."""


class WrongBusinessDate(Exception):
    """The bank is not on the date the caller asked to close."""


def run_eod(
    conn: psycopg.Connection, steps: Sequence[Step], close_date: date | None = None
) -> RunResult:
    """Run, or restart, the EOD for the current business date.

    A restart should name the date it means to close. If the crash came just
    after the date roll, that day is in fact finished and the bank is already on
    the next one: with close_date every step is skipped, without it the restart
    would close the new day as well.
    """
    if conn.info.transaction_status != TransactionStatus.IDLE:
        # Inside an open transaction the commits below would only be savepoints.
        raise RuntimeError("run_eod needs a connection with no open transaction")

    _lock(conn)
    try:
        # Read once: the date roll changes it, but the checkpoints of this run
        # belong to the day being closed.
        with conn.transaction():
            row = conn.execute("SELECT today FROM business_date").fetchone()
        if row is None:
            raise RuntimeError("business_date is empty; load the bank data first")
        business_date = close_date or row[0]
        if business_date != row[0] and not _all_done(conn, business_date, steps):
            raise WrongBusinessDate(f"asked to close {business_date}, but the bank is on {row[0]}")
        return RunResult(business_date, [_run_step(conn, business_date, s) for s in steps])
    finally:
        # PostgreSQL drops the lock by itself if the connection is gone.
        if not conn.closed:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_unlock(%s)", (EOD_LOCK,))


def _lock(conn: psycopg.Connection) -> None:
    with conn.transaction():
        row = conn.execute("SELECT pg_try_advisory_lock(%s)", (EOD_LOCK,)).fetchone()
    if not row[0]:
        raise EodAlreadyRunning("another EOD run is in progress")


def _all_done(conn: psycopg.Connection, business_date: date, steps: Sequence[Step]) -> bool:
    with conn.transaction():
        done = conn.execute(
            "SELECT step_name FROM eod_checkpoints WHERE business_date = %s AND status = 'DONE'",
            (business_date,),
        ).fetchall()
    return {step.name for step in steps} <= {name for (name,) in done}


def _run_step(conn: psycopg.Connection, business_date: date, step: Step) -> StepResult:
    key = (business_date, step.name)

    with conn.transaction():
        done = conn.execute(
            "SELECT rows_processed FROM eod_checkpoints"
            " WHERE business_date = %s AND step_name = %s AND status = 'DONE'",
            key,
        ).fetchone()
        if done:
            return StepResult(step.name, skipped=True, rows_processed=done[0])
        conn.execute(
            """
            INSERT INTO eod_checkpoints AS c (business_date, step_name, status)
            VALUES (%s, %s, 'RUNNING')
            ON CONFLICT (business_date, step_name) DO UPDATE
            SET status = 'RUNNING', attempts = c.attempts + 1, rows_processed = NULL,
                error = NULL, started_at = clock_timestamp(), finished_at = NULL
            """,
            key,
        )

    try:
        with conn.transaction():
            rows = step.run(conn, business_date)
            _finish(conn, key, "DONE", rows=rows)
    except Exception as exc:
        # With the connection lost nothing can be recorded: the checkpoint stays
        # RUNNING, and a restart treats that the same way as FAILED.
        if not conn.closed:
            with conn.transaction():
                _finish(conn, key, "FAILED", error=f"{type(exc).__name__}: {exc}")
        raise StepFailed(f"step {step.name!r} failed for {business_date}: {exc}") from exc
    return StepResult(step.name, skipped=False, rows_processed=rows)


def _finish(
    conn: psycopg.Connection,
    key: tuple[date, str],
    status: str,
    rows: int | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        "UPDATE eod_checkpoints SET status = %s, rows_processed = %s, error = %s,"
        " finished_at = clock_timestamp() WHERE business_date = %s AND step_name = %s",
        (status, rows, error, *key),
    )
