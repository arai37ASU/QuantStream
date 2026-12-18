"""Upsert behaviour against a real TimescaleDB (see conftest.py)."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantstream import db

pytestmark = pytest.mark.db


def make_prices(ticker="AAPL", closes=(100.0, 101.0, 102.0), start=date(2024, 1, 2)):
    dates = pd.bdate_range(start, periods=len(closes)).date
    return pd.DataFrame({
        "ticker": ticker,
        "trade_date": dates,
        "open": closes,
        "high": [c + 1 for c in closes],
        "low": [c - 1 for c in closes],
        "close": closes,
        "adj_close": closes,
        "volume": pd.array([1_000] * len(closes), dtype="Int64"),
    })


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_first_load_inserts_every_row(conn):
    result = db.upsert_prices(conn, make_prices())
    assert (result.inserted, result.updated, result.unchanged) == (3, 0, 0)
    assert count(conn, "prices") == 3


def test_rerunning_same_batch_does_not_duplicate_or_rewrite(conn):
    batch = make_prices()
    db.upsert_prices(conn, batch)
    first_stamp = conn.execute("SELECT max(updated_at) FROM prices").fetchone()[0]

    result = db.upsert_prices(conn, batch)

    assert (result.inserted, result.updated, result.unchanged) == (0, 0, 3)
    assert count(conn, "prices") == 3
    # Unchanged rows are not rewritten, so updated_at stays put.
    assert conn.execute("SELECT max(updated_at) FROM prices").fetchone()[0] == first_stamp


def test_changed_value_is_updated_in_place(conn):
    db.upsert_prices(conn, make_prices())
    revised = make_prices()
    revised.loc[1, "adj_close"] = 99.5  # e.g. a dividend restated the adjusted price

    result = db.upsert_prices(conn, revised)

    assert (result.inserted, result.updated, result.unchanged) == (0, 1, 2)
    stored = conn.execute(
        "SELECT adj_close FROM prices WHERE trade_date = %s", (revised.loc[1, "trade_date"],)
    ).fetchone()[0]
    assert stored == 99.5


def test_float_noise_from_the_source_is_not_an_update(conn):
    db.upsert_prices(conn, make_prices())
    noisy = make_prices()
    # The kind of drift Yahoo's adjusted prices show between two requests.
    noisy["adj_close"] = noisy["adj_close"] * (1 + 7.6e-7)

    result = db.upsert_prices(conn, noisy)

    assert (result.inserted, result.updated, result.unchanged) == (0, 0, 3)


def test_value_appearing_where_there_was_null_is_an_update(conn):
    batch = make_prices()
    batch["open"] = np.nan
    db.upsert_prices(conn, batch)

    result = db.upsert_prices(conn, make_prices())  # open now has values

    assert result.updated == 3


def test_overlapping_batch_inserts_only_new_dates(conn):
    db.upsert_prices(conn, make_prices(closes=(100.0, 101.0, 102.0)))
    # Starts one day later: two dates overlap, two are new.
    later = make_prices(closes=(101.0, 102.0, 103.0, 104.0), start=date(2024, 1, 3))

    result = db.upsert_prices(conn, later)

    assert (result.inserted, result.updated, result.unchanged) == (2, 0, 2)
    assert count(conn, "prices") == 5


def test_same_dates_for_different_tickers_are_separate_rows(conn):
    db.upsert_prices(conn, make_prices("AAPL"))
    result = db.upsert_prices(conn, make_prices("MSFT"))
    assert result.inserted == 3
    assert count(conn, "prices") == 6


def test_null_volume_round_trips_and_counts_as_unchanged(conn):
    batch = make_prices()
    batch["volume"] = pd.array([None, 5, None], dtype="Int64")
    db.upsert_prices(conn, batch)
    # NULL vs NULL must compare as "not distinct", or this would report updates.
    result = db.upsert_prices(conn, batch)
    assert result.unchanged == 3


def test_duplicate_keys_in_one_batch_are_rejected(conn):
    batch = pd.concat([make_prices(), make_prices().iloc[[0]]])
    with pytest.raises(ValueError, match="duplicate"):
        db.upsert_prices(conn, batch)
    assert count(conn, "prices") == 0


def test_feature_upsert_is_idempotent_and_keeps_nulls(conn):
    features = pd.DataFrame({
        "ticker": "AAPL",
        "trade_date": pd.bdate_range("2024-01-02", periods=3).date,
        "adj_close": [100.0, 101.0, 102.0],
        "daily_return": [np.nan, 0.01, 0.0099],
        "volatility_20d": np.nan,
        "rsi_14": np.nan,
        "bb_middle": np.nan,
        "bb_upper": np.nan,
        "bb_lower": np.nan,
    })
    assert db.upsert_features(conn, features).inserted == 3
    again = db.upsert_features(conn, features)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 3)
    assert conn.execute(
        "SELECT count(*) FROM features WHERE daily_return IS NULL"
    ).fetchone()[0] == 1
