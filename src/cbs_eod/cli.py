"""Command line: cbs-eod load | run | status.

    cbs-eod load --accounts 500 --seed 2026
    cbs-eod run               # close the current business date
    cbs-eod run --days 5      # close five days in a row
    cbs-eod run --date 2026-01-30   # restart: name the day being closed
    cbs-eod status

The database comes from --dsn, then CBS_DSN, then the local default.
"""

import argparse
import sys
from datetime import date

import psycopg

from cbs_eod.data import generate, load
from cbs_eod.db import connect
from cbs_eod.runner import EodAlreadyRunning, RunResult, StepFailed, WrongBusinessDate, run_eod
from cbs_eod.steps import STEPS


def cmd_load(conn: psycopg.Connection, args: argparse.Namespace) -> int:
    data = generate(accounts=args.accounts, seed=args.seed)
    load(conn, data)
    print(
        f"Loaded {len(data.accounts)} accounts, {len(data.transactions)} transactions,"
        f" {len(data.standing_instructions)} standing instructions (seed {args.seed})."
    )
    print(f"Business date: {data.business_date:%a %Y-%m-%d}")
    return 0


def format_run(result: RunResult, next_date: date) -> str:
    lines = [f"EOD for {result.business_date:%a %Y-%m-%d}"]
    for step in result.steps:
        note = "skipped (already done)" if step.skipped else "done"
        lines.append(f"  {step.name:<22} {step.rows_processed:>6} rows   {note}")
    lines.append(f"Next business date: {next_date:%a %Y-%m-%d}")
    return "\n".join(lines)


def cmd_run(conn: psycopg.Connection, args: argparse.Namespace) -> int:
    close_date = args.date
    for _ in range(args.days):
        try:
            result = run_eod(conn, STEPS, close_date)
        except (StepFailed, EodAlreadyRunning, WrongBusinessDate) as exc:
            print(f"EOD stopped: {exc}", file=sys.stderr)
            print("Fix the cause and run again; finished steps will be skipped.", file=sys.stderr)
            return 1
        print(format_run(result, _today(conn)))
        close_date = None  # only the first day can be a restart
    return 0


def status_report(conn: psycopg.Connection) -> str:
    today = _today(conn)
    with conn.transaction():
        last = conn.execute("SELECT max(business_date) FROM eod_checkpoints").fetchone()[0]
        checkpoints = conn.execute(
            "SELECT step_name, status, attempts, rows_processed, error FROM eod_checkpoints"
            " WHERE business_date = %s",
            (last,),
        ).fetchall()
        accounts = conn.execute(
            "SELECT status, count(*) FROM accounts GROUP BY status ORDER BY status"
        ).fetchall()
        accrued = conn.execute(
            "SELECT count(*), coalesce(sum(amount), 0) FROM interest_accruals"
        ).fetchone()
        sweeps = conn.execute(
            "SELECT outcome, count(*) FROM si_executions GROUP BY outcome ORDER BY outcome"
        ).fetchall()

    lines = [f"Business date: {today:%a %Y-%m-%d}"]
    if last is None:
        lines.append("No EOD has run yet.")
    else:
        by_name = {row[0]: row[1:] for row in checkpoints}
        lines.append(f"Last EOD: {last:%a %Y-%m-%d}")
        for step in STEPS:
            state, attempts, rows, error = by_name.get(step.name, ("PENDING", 0, None, None))
            detail = f"{rows} rows" if rows is not None else (error or "")
            lines.append(f"  {step.name:<22} {state:<8} attempts {attempts}  {detail}".rstrip())
    lines.append("Accounts: " + ", ".join(f"{s} {n}" for s, n in accounts))
    lines.append(f"Interest accrued: {accrued[0]} day-rows, Rs {accrued[1]:,.2f}")
    if sweeps:
        lines.append("Standing instructions: " + ", ".join(f"{o} {n}" for o, n in sweeps))
    return "\n".join(lines)


def cmd_status(conn: psycopg.Connection, args: argparse.Namespace) -> int:
    print(status_report(conn))
    return 0


def _today(conn: psycopg.Connection) -> date:
    with conn.transaction():
        return conn.execute("SELECT today FROM business_date").fetchone()[0]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cbs-eod", description=__doc__.splitlines()[0])
    parser.add_argument("--dsn", help="PostgreSQL connection string")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("load", help="recreate the schema and load synthetic data")
    p.add_argument("--accounts", type=int, default=500)
    p.add_argument("--seed", type=int, default=2026)
    p.set_defaults(func=cmd_load)

    p = sub.add_parser("run", help="run (or restart) the end-of-day batch")
    p.add_argument("--date", type=date.fromisoformat, help="the business date being closed")
    p.add_argument("--days", type=int, default=1, help="close this many days in a row")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("status", help="business date, last EOD checkpoints, totals")
    p.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "days", 1) < 1:
        print("--days must be at least 1", file=sys.stderr)
        return 2
    with connect(args.dsn) as conn:
        try:
            return args.func(conn, args)
        except psycopg.errors.UndefinedTable:
            print("No bank data found; run `cbs-eod load` first.", file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())
