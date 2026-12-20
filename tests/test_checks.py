"""Data checks, against tables with known problems."""

from datetime import date

import pandas as pd
import pytest

from quantstream import checks, db, features

pytestmark = pytest.mark.db

LAST_DAY = date(2024, 1, 12)  # a Friday


@pytest.fixture
def loaded(conn):
    """Ten clean trading days of prices and features for TEST."""
    days = [d.date() for d in pd.bdate_range("2024-01-01", LAST_DAY)]
    prices = pd.DataFrame({
        "ticker": "TEST", "trade_date": days, "open": 100.0, "high": 101.0, "low": 99.0,
        "close": 100.0, "adj_close": 100.0, "volume": 1_000,
    })
    db.upsert_prices(conn, prices)
    db.upsert_features(conn, features.compute_features(db.load_prices(conn, "TEST")))
    return conn


def test_good_data_passes(loaded):
    assert checks.check_ticker(loaded, "TEST", today=LAST_DAY) == []


def test_long_weekend_is_not_stale(loaded):
    # Friday's bar is still the latest one on the Tuesday after a Monday holiday.
    assert checks.check_ticker(loaded, "TEST", today=date(2024, 1, 16)) == []


def test_stale_prices_are_reported(loaded):
    problems = checks.check_ticker(loaded, "TEST", today=date(2024, 1, 18))
    assert problems == ["latest price is from 2024-01-12, 6 days ago"]


def test_missing_features_are_reported(loaded):
    loaded.execute("DELETE FROM features WHERE trade_date >= '2024-01-11'")
    problems = checks.check_ticker(loaded, "TEST", today=LAST_DAY)
    assert problems == ["2 price row(s) have no features"]


def test_unknown_ticker_is_reported(loaded):
    assert checks.check_ticker(loaded, "NOPE", today=LAST_DAY) == ["no prices stored"]
