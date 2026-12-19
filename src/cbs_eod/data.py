"""Synthetic bank data: the same seed always gives the same accounts.

Generation is plain Python with no database, so it can be tested on its own;
load() writes the result to PostgreSQL in one transaction.
"""

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import psycopg

from cbs_eod.db import install_schema

# A Friday, so the first date roll has to skip a weekend.
START_DATE = date(2026, 1, 30)

# A few fixed-date holidays, enough to exercise the calendar. A real bank loads
# the full list for each state every year.
HOLIDAYS = {
    date(2026, 1, 26): "Republic Day",
    date(2026, 8, 15): "Independence Day",
    date(2026, 10, 2): "Gandhi Jayanti",
    date(2026, 12, 25): "Christmas Day",
    date(2027, 1, 26): "Republic Day",
}

FIRST_ACCOUNT_NO = 100001
SAVINGS_RATE = Decimal("2.75")
DORMANT_SHARE = 0.08
CLOSED_SHARE = 0.03


@dataclass(frozen=True)
class Account:
    account_no: int
    customer_name: str
    account_type: str
    annual_rate: Decimal
    balance: Decimal
    status: str
    opened_on: date
    last_customer_txn_on: date


@dataclass(frozen=True)
class Transaction:
    account_no: int
    value_date: date
    direction: str
    amount: Decimal
    narration: str
    reference: str


@dataclass(frozen=True)
class StandingInstruction:
    si_id: int
    from_account: int
    to_account: int
    amount: Decimal
    day_of_month: int
    next_run_date: date


@dataclass
class BankData:
    business_date: date
    holidays: dict[date, str] = field(default_factory=lambda: dict(HOLIDAYS))
    accounts: list[Account] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)
    standing_instructions: list[StandingInstruction] = field(default_factory=list)


def _money(rng: random.Random, low: int, high: int) -> Decimal:
    """A random amount between low and high rupees, exact to the paisa."""
    return Decimal(rng.randint(low * 100, high * 100)) / 100


def _next_on_day(day: int, today: date) -> date:
    """The first date on or after today that falls on this day of the month."""
    if day >= today.day:
        return today.replace(day=day)
    first_of_next = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    return first_of_next.replace(day=day)


def _account_history(
    rng: random.Random, account_no: int, today: date
) -> tuple[Account, list[Transaction]]:
    is_savings = rng.random() < 0.8
    opened_on = today - timedelta(days=rng.randint(1100, 3000))

    fate = rng.random()
    closed = fate < CLOSED_SHARE
    if CLOSED_SHARE <= fate < CLOSED_SHARE + DORMANT_SHARE:
        # Untouched for over two years but still ACTIVE: work for the dormancy step.
        last_active = today - timedelta(days=rng.randint(740, 1000))
    else:
        last_active = today - timedelta(days=rng.randint(1, 300))

    span = (last_active - opened_on).days
    middle_dates = [opened_on + timedelta(days=rng.randint(0, span)) for _ in range(rng.randint(1, 6))]

    balance = Decimal(0)
    transactions = []

    def post(when: date, direction: str, amount: Decimal, narration: str) -> None:
        nonlocal balance
        balance += amount if direction == "C" else -amount
        reference = f"HIST-{account_no}-{len(transactions) + 1:03d}"
        transactions.append(Transaction(account_no, when, direction, amount, narration, reference))

    post(opened_on, "C", _money(rng, 1_000, 100_000), "Opening deposit")
    for when in sorted(middle_dates):
        withdrawal = _money(rng, 100, 20_000)
        if rng.random() < 0.5 and withdrawal <= balance:
            post(when, "D", withdrawal, "Cash withdrawal")
        else:
            post(when, "C", _money(rng, 100, 20_000), "Cash deposit")
    if closed:
        post(last_active, "D", balance, "Account closure")
    else:
        post(last_active, "C", _money(rng, 100, 5_000), "Cash deposit")

    account = Account(
        account_no=account_no,
        customer_name=f"Customer {account_no - FIRST_ACCOUNT_NO + 1:05d}",
        account_type="SAVINGS" if is_savings else "CURRENT",
        annual_rate=SAVINGS_RATE if is_savings else Decimal("0.00"),
        balance=balance,
        status="CLOSED" if closed else "ACTIVE",
        opened_on=opened_on,
        last_customer_txn_on=last_active,
    )
    return account, transactions


def generate(accounts: int = 500, seed: int = 2026, today: date = START_DATE) -> BankData:
    """Build accounts, their history, and one standing instruction per five accounts."""
    if accounts < 10:
        raise ValueError("at least 10 accounts are needed")
    rng = random.Random(seed)
    data = BankData(business_date=today)

    for account_no in range(FIRST_ACCOUNT_NO, FIRST_ACCOUNT_NO + accounts):
        account, history = _account_history(rng, account_no, today)
        data.accounts.append(account)
        data.transactions.extend(history)

    open_accounts = [a for a in data.accounts if a.status == "ACTIVE"]
    for si_id in range(1, accounts // 5 + 1):
        payer, payee = rng.sample(open_accounts, 2)
        # About one in ten asks for more than the payer has, to exercise the
        # insufficient-funds path of the sweep.
        if rng.random() < 0.1:
            amount = payer.balance + _money(rng, 1, 5_000)
        else:
            amount = _money(rng, 100, 2_000)
        day = rng.randint(1, 28)
        data.standing_instructions.append(
            StandingInstruction(
                si_id, payer.account_no, payee.account_no, amount, day, _next_on_day(day, today)
            )
        )
    return data


def load(conn: psycopg.Connection, data: BankData) -> None:
    """Recreate the schema and load the data; all of it or none of it."""
    with conn.transaction(), conn.cursor() as cur:
        install_schema(conn)
        cur.execute("INSERT INTO business_date (today) VALUES (%s)", (data.business_date,))
        cur.executemany(
            "INSERT INTO holidays (holiday_date, name) VALUES (%s, %s)", data.holidays.items()
        )
        with cur.copy(
            "COPY accounts (account_no, customer_name, account_type, annual_rate, balance,"
            " status, opened_on, last_customer_txn_on) FROM STDIN"
        ) as copy:
            for a in data.accounts:
                copy.write_row((
                    a.account_no, a.customer_name, a.account_type, a.annual_rate, a.balance,
                    a.status, a.opened_on, a.last_customer_txn_on,
                ))
        with cur.copy(
            "COPY transactions (account_no, value_date, direction, amount, initiated_by,"
            " narration, reference) FROM STDIN"
        ) as copy:
            for t in data.transactions:
                copy.write_row((
                    t.account_no, t.value_date, t.direction, t.amount, "CUSTOMER",
                    t.narration, t.reference,
                ))
        with cur.copy(
            "COPY standing_instructions (si_id, from_account, to_account, amount,"
            " day_of_month, next_run_date) FROM STDIN"
        ) as copy:
            for s in data.standing_instructions:
                copy.write_row((
                    s.si_id, s.from_account, s.to_account, s.amount, s.day_of_month,
                    s.next_run_date,
                ))
