from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from quantstream.clean import find_gaps, validate
from quantstream.fetch import NEW_YORK, fetch_end_date, normalize


def bar(day, open_=10.0, high=11.0, low=9.0, close=10.5, adj=10.4, volume=100, ticker="AAPL"):
    return {"ticker": ticker, "trade_date": day, "open": open_, "high": high, "low": low,
            "close": close, "adj_close": adj, "volume": volume}


TODAY = date(2024, 1, 31)


def test_good_rows_pass_untouched():
    df = pd.DataFrame([bar(date(2024, 1, 2)), bar(date(2024, 1, 3))])
    clean, rejected = validate(df, today=TODAY)
    assert len(clean) == 2
    assert rejected.empty


@pytest.mark.parametrize("row, reason", [
    (bar(date(2024, 1, 3), close=np.nan), "missing_close"),
    (bar(date(2024, 1, 3), adj=None), "missing_close"),
    (bar(date(2024, 1, 3), low=0.0), "non_positive"),
    (bar(date(2024, 1, 3), close=-5.0), "non_positive"),
    (bar(date(2024, 1, 3), high=8.0), "high_below_low"),
    (bar(date(2024, 1, 3), close=12.0), "outside_range"),
    (bar(date(2024, 1, 3), volume=-1), "negative_volume"),
    (bar(date(2024, 2, 5)), "future_date"),
])
def test_bad_rows_are_rejected_with_reason(row, reason):
    df = pd.DataFrame([bar(date(2024, 1, 2)), row])
    clean, rejected = validate(df, today=TODAY)
    assert list(clean["trade_date"]) == [date(2024, 1, 2)]
    assert list(rejected["reason"]) == [reason]


def test_duplicate_date_keeps_last_row():
    df = pd.DataFrame([bar(date(2024, 1, 2), close=10.0), bar(date(2024, 1, 2), close=10.8)])
    clean, rejected = validate(df, today=TODAY)
    assert list(clean["close"]) == [10.8]
    assert list(rejected["reason"]) == ["duplicate_date"]


def test_missing_volume_is_kept_as_null():
    df = pd.DataFrame([bar(date(2024, 1, 2), volume=None)])
    clean, _ = validate(df, today=TODAY)
    assert len(clean) == 1
    assert clean["volume"].isna().all()


def test_output_is_sorted_by_date():
    df = pd.DataFrame([bar(date(2024, 1, 3)), bar(date(2024, 1, 2))])
    clean, _ = validate(df, today=TODAY)
    assert list(clean["trade_date"]) == [date(2024, 1, 2), date(2024, 1, 3)]


def test_weekends_and_holidays_are_not_gaps_but_longer_breaks_are():
    dates = pd.Series([
        date(2024, 1, 12),  # Friday
        date(2024, 1, 16),  # Tuesday after MLK day: 4 days, normal
        date(2024, 1, 17),
        date(2024, 1, 25),  # 8 days: data is missing
    ])
    assert find_gaps(dates) == [(date(2024, 1, 17), date(2024, 1, 25))]


def test_normalize_maps_yfinance_layout():
    index = pd.DatetimeIndex(["2024-01-02", "2024-01-03"]).tz_localize("America/New_York")
    raw = pd.DataFrame({
        "Open": [1.0, 2.0], "High": [1.5, 2.5], "Low": [0.5, 1.5],
        "Close": [1.2, 2.2], "Adj Close": [1.1, 2.1], "Volume": [10, 20],
    }, index=index)
    df = normalize(raw, "AAPL")
    assert list(df.columns) == ["ticker", "trade_date", "open", "high", "low",
                                "close", "adj_close", "volume"]
    assert list(df["trade_date"]) == [date(2024, 1, 2), date(2024, 1, 3)]
    assert list(df["adj_close"]) == [1.1, 2.1]
    assert (df["ticker"] == "AAPL").all()


def test_normalize_empty_download_gives_empty_frame():
    assert normalize(pd.DataFrame(), "NOPE").empty


def test_normalize_rejects_unexpected_layout():
    with pytest.raises(ValueError, match="missing columns"):
        normalize(pd.DataFrame({"Close": [1.0]}, index=pd.DatetimeIndex(["2024-01-02"])), "AAPL")


def test_today_is_excluded_until_the_session_is_final():
    before_close = datetime(2024, 1, 2, 15, 0, tzinfo=NEW_YORK)
    after_close = datetime(2024, 1, 2, 17, 0, tzinfo=NEW_YORK)
    assert fetch_end_date(before_close) == date(2024, 1, 2)  # exclusive: up to Jan 1
    assert fetch_end_date(after_close) == date(2024, 1, 3)   # includes Jan 2
