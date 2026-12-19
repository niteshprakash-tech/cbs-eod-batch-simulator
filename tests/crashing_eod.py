"""Run the EOD in its own process and kill it at a chosen point.

Usage: python crashing_eod.py CLOSE_DATE STEP POINT

SIGKILL gives Python no chance to roll back, close the connection or record a
failure, which is what a power cut or the kernel's out-of-memory killer does.
"""

import os
import signal
import sys
from dataclasses import replace
from datetime import date

from cbs_eod import steps
from cbs_eod.db import connect
from cbs_eod.runner import run_eod


def die():
    os.kill(os.getpid(), signal.SIGKILL)


def crashing(step, point):
    def run(conn, business_date):
        if point == "before":
            die()
        rows = step.run(conn, business_date)
        if point == "uncommitted":
            die()
        return rows

    return replace(step, run=run)


def die_between_two_legs():
    """Kill the sweep after its third debit, before the matching credit."""
    post = steps._post
    debits = 0

    def post_or_die(conn, account_no, value_date, direction, *rest):
        nonlocal debits
        post(conn, account_no, value_date, direction, *rest)
        debits += direction == "D"
        if debits == 3:
            die()

    steps._post = post_or_die


def main(close_date, step_name, point):
    names = [s.name for s in steps.STEPS]
    crash_at = names.index(step_name)
    if point == "between_legs":
        die_between_two_legs()
    plan = [crashing(s, point) if i == crash_at else s for i, s in enumerate(steps.STEPS)]
    if point == "committed":
        plan = plan[: crash_at + 1]
    with connect() as conn:
        run_eod(conn, plan, close_date)
        die()


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]), sys.argv[2], sys.argv[3])
