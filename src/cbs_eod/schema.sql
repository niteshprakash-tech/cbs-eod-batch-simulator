-- Everything lives in its own schema, so a reload never touches other tables.
DROP SCHEMA IF EXISTS cbs CASCADE;
CREATE SCHEMA cbs;
SET search_path TO cbs;

-- The bank's own calendar date. One row only: the CHECK on the key enforces it.
CREATE TABLE business_date (
    id            boolean PRIMARY KEY DEFAULT true CHECK (id),
    today         date NOT NULL
);

-- Days the bank is closed, other than weekends.
CREATE TABLE holidays (
    holiday_date  date PRIMARY KEY,
    name          text NOT NULL
);

CREATE TABLE accounts (
    account_no           bigint PRIMARY KEY,
    customer_name        text NOT NULL,
    account_type         text NOT NULL CHECK (account_type IN ('SAVINGS', 'CURRENT')),
    annual_rate          numeric(5, 2) NOT NULL CHECK (annual_rate >= 0),
    balance              numeric(15, 2) NOT NULL CHECK (balance >= 0),
    status               text NOT NULL CHECK (status IN ('ACTIVE', 'DORMANT', 'CLOSED')),
    opened_on            date NOT NULL,
    -- Dormancy looks only at what the customer did, not at bank postings.
    last_customer_txn_on date NOT NULL,
    CHECK (last_customer_txn_on >= opened_on)
);

CREATE TABLE transactions (
    txn_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_no   bigint NOT NULL REFERENCES accounts,
    value_date   date NOT NULL,
    direction    char(1) NOT NULL CHECK (direction IN ('C', 'D')),
    amount       numeric(15, 2) NOT NULL CHECK (amount > 0),
    initiated_by text NOT NULL CHECK (initiated_by IN ('CUSTOMER', 'SYSTEM')),
    narration    text NOT NULL,
    -- A batch step builds the same reference on every attempt, so a second
    -- posting of the same entry is refused by the database itself.
    reference    text NOT NULL UNIQUE
);
CREATE INDEX transactions_account_idx ON transactions (account_no, value_date);

-- One accrual per account per day, kept to 6 decimals and rounded only when
-- the interest is paid.
CREATE TABLE interest_accruals (
    account_no   bigint NOT NULL REFERENCES accounts,
    accrual_date date NOT NULL,
    balance      numeric(15, 2) NOT NULL,
    annual_rate  numeric(5, 2) NOT NULL,
    amount       numeric(18, 6) NOT NULL CHECK (amount >= 0),
    PRIMARY KEY (account_no, accrual_date)
);

CREATE TABLE standing_instructions (
    si_id         bigint PRIMARY KEY,
    from_account  bigint NOT NULL REFERENCES accounts,
    to_account    bigint NOT NULL REFERENCES accounts,
    amount        numeric(15, 2) NOT NULL CHECK (amount > 0),
    day_of_month  integer NOT NULL CHECK (day_of_month BETWEEN 1 AND 28),
    next_run_date date NOT NULL,
    active        boolean NOT NULL DEFAULT true,
    CHECK (from_account <> to_account)
);
CREATE INDEX standing_instructions_due_idx
    ON standing_instructions (next_run_date) WHERE active;

-- What happened to each due instruction. One row per due date, so an instruction
-- can be tried only once for a month, whether it was paid or not.
CREATE TABLE si_executions (
    si_id         bigint NOT NULL REFERENCES standing_instructions,
    due_date      date NOT NULL,
    business_date date NOT NULL,
    amount        numeric(15, 2) NOT NULL,
    outcome       text NOT NULL CHECK (outcome IN
                      ('PAID', 'INSUFFICIENT_FUNDS', 'PAYER_NOT_ACTIVE', 'PAYEE_CLOSED')),
    PRIMARY KEY (si_id, due_date),
    CHECK (business_date >= due_date)
);

-- The restart point: one row per step per business date.
CREATE TABLE eod_checkpoints (
    business_date  date NOT NULL,
    step_name      text NOT NULL,
    status         text NOT NULL CHECK (status IN ('RUNNING', 'DONE', 'FAILED')),
    attempts       integer NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    rows_processed integer,
    error          text,
    started_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at    timestamptz,
    PRIMARY KEY (business_date, step_name),
    CHECK ((status = 'RUNNING') = (finished_at IS NULL))
);
