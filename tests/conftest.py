import os

import psycopg
import pytest

from cbs_eod.data import generate, load
from cbs_eod.db import connect


@pytest.fixture(scope="session")
def bank():
    return generate(accounts=200)


@pytest.fixture
def conn(bank):
    """A connection to a freshly loaded bank; every test starts from the same data."""
    try:
        connection = connect()
    except psycopg.OperationalError as exc:
        # CI sets CBS_REQUIRE_DB so a missing database fails instead of skipping.
        if os.environ.get("CBS_REQUIRE_DB"):
            raise
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    with connection:
        load(connection, bank)
        yield connection
