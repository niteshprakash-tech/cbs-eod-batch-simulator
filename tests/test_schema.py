from dataclasses import replace

import psycopg
import pytest
from psycopg import errors

from cbs_eod.data import START_DATE, load


def test_load_writes_every_row(conn, bank):
    def count(table):
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    assert count("accounts") == len(bank.accounts)
    assert count("transactions") == len(bank.transactions)
    assert count("standing_instructions") == len(bank.standing_instructions)
    assert conn.execute("SELECT today FROM business_date").fetchall() == [(START_DATE,)]


def test_balances_agree_with_transactions(conn):
    mismatches = conn.execute(
        """
        SELECT a.account_no
        FROM accounts a JOIN transactions t USING (account_no)
        GROUP BY a.account_no, a.balance
        HAVING a.balance <> sum(CASE t.direction WHEN 'C' THEN t.amount ELSE -t.amount END)
        """
    ).fetchall()
    assert mismatches == []


def test_last_customer_date_agrees_with_transactions(conn):
    mismatches = conn.execute(
        """
        SELECT a.account_no
        FROM accounts a JOIN transactions t USING (account_no)
        WHERE t.initiated_by = 'CUSTOMER'
        GROUP BY a.account_no, a.last_customer_txn_on
        HAVING a.last_customer_txn_on <> max(t.value_date)
        """
    ).fetchall()
    assert mismatches == []


def test_reload_replaces_the_data(conn, bank):
    load(conn, bank)
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == len(bank.accounts)


ACCRUAL = "INSERT INTO interest_accruals VALUES (100001, '2026-01-30', 1000, 2.75, 0.075342)"
POSTING = """
    INSERT INTO transactions
        (account_no, value_date, direction, amount, initiated_by, narration, reference)
    VALUES (100001, '2026-01-30', 'C', 10, 'SYSTEM', 'Test', 'SI-1-20260130-C')
"""
CHECKPOINT = """
    INSERT INTO eod_checkpoints (business_date, step_name, status)
    VALUES ('2026-01-30', 'interest', 'RUNNING')
"""


@pytest.mark.parametrize("statement", [ACCRUAL, POSTING, CHECKPOINT])
def test_database_refuses_the_same_entry_twice(conn, statement):
    conn.execute(statement)
    with pytest.raises(errors.UniqueViolation):
        conn.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO business_date (id, today) VALUES (false, '2026-01-31')",
        "UPDATE accounts SET balance = -0.01 WHERE account_no = 100001",
        "UPDATE standing_instructions SET to_account = from_account",
        "INSERT INTO eod_checkpoints (business_date, step_name, status)"
        " VALUES ('2026-01-30', 'interest', 'DONE')",
    ],
    ids=["second business date", "overdrawn", "sweep to itself", "done without finish time"],
)
def test_database_refuses_invalid_rows(conn, statement):
    with pytest.raises(errors.CheckViolation):
        conn.execute(statement)


def test_failed_load_leaves_old_data_in_place(conn, bank):
    broken = replace(bank, accounts=bank.accounts + bank.accounts[:1])
    with pytest.raises(psycopg.Error):
        load(conn, broken)
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == len(bank.accounts)
