import os

import pytest

from quantstream import db

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://quantstream:quantstream@localhost:5433/quantstream_test",
)


@pytest.fixture
def conn():
    """A connection to the test database with empty tables.

    Skips (rather than fails) when no database is reachable, so the pure
    feature tests still run on a laptop without Docker. CI sets
    REQUIRE_TEST_DB=1 so a missing database fails the build instead.
    """
    try:
        connection = db.connect(TEST_DATABASE_URL)
    except Exception as exc:
        if os.environ.get("REQUIRE_TEST_DB"):
            raise
        pytest.skip(f"test database not reachable: {exc}")
    db.apply_schema(connection)
    connection.execute("TRUNCATE prices, features")
    connection.commit()
    yield connection
    connection.close()
