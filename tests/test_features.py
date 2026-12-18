"""Feature calculations on small inputs whose answers are worked out by hand."""

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantstream.features import (bollinger_bands, compute_features, daily_returns, rsi,
                                  rolling_volatility)


def series(*values):
    return pd.Series(values, dtype=float)


def test_daily_returns():
    # 100 -> 110 is +10%, 110 -> 99 is -10%. The first day has no previous price.
    result = daily_returns(series(100, 110, 99))
    assert math.isnan(result[0])
    assert result[1] == pytest.approx(0.10)
    assert result[2] == pytest.approx(-0.10)


def test_returns_do_not_fill_across_a_missing_price():
    # Bad rows are removed before this point, but if a NaN slips through it
    # must not be treated as "no change" (pct_change's old default did that).
    result = daily_returns(series(100, np.nan, 110))
    assert math.isnan(result[1]) and math.isnan(result[2])


def test_rolling_volatility_window_of_two():
    # Window [0.01, -0.01]: mean 0, sample std = sqrt((0.01^2 + 0.01^2) / 1) = 0.0141421
    # Annualized: 0.0141421 * sqrt(252) = 0.2244994
    returns = series(np.nan, 0.01, -0.01, 0.01)
    result = rolling_volatility(returns, window=2)
    assert math.isnan(result[0]) and math.isnan(result[1])  # window touches the NaN
    assert result[2] == pytest.approx(0.2244994, rel=1e-6)
    assert result[3] == pytest.approx(0.2244994, rel=1e-6)


def test_volatility_of_constant_returns_is_zero():
    result = rolling_volatility(series(*[0.002] * 25), window=20)
    assert result.iloc[-1] == pytest.approx(0.0)


def test_rsi_wilder_smoothing_by_hand():
    # Closes 10, 11, 12, 11, 12, 13 -> changes +1, +1, -1, +1, +1. Period 3.
    # Day 3: first averages are simple means of the first 3 changes:
    #   gain = 2/3, loss = 1/3, RS = 2,   RSI = 100 - 100/3    = 66.6667
    # Day 4: gain = (2/3*2 + 1)/3 = 7/9,  loss = (1/3*2 + 0)/3 = 2/9
    #   RS = 3.5,  RSI = 100 - 100/4.5  = 77.7778
    # Day 5: gain = (7/9*2 + 1)/3 = 23/27, loss = (2/9*2)/3 = 4/27
    #   RS = 5.75, RSI = 100 - 100/6.75 = 85.1852
    result = rsi(series(10, 11, 12, 11, 12, 13), period=3)
    assert result[:3].isna().all()
    assert result[3] == pytest.approx(66.6667, abs=1e-4)
    assert result[4] == pytest.approx(77.7778, abs=1e-4)
    assert result[5] == pytest.approx(85.1852, abs=1e-4)


def test_rsi_edge_cases():
    assert rsi(series(1, 2, 3, 4, 5), period=3).iloc[-1] == 100.0  # only gains
    assert rsi(series(5, 4, 3, 2, 1), period=3).iloc[-1] == 0.0    # only losses
    assert rsi(series(7, 7, 7, 7, 7), period=3).iloc[-1] == 50.0   # flat
    assert rsi(series(1, 2, 3), period=3).isna().all()             # not enough history


def test_rsi_stays_between_0_and_100_on_random_walk():
    rng = np.random.default_rng(0)
    prices = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.02, 500)))
    values = rsi(prices).dropna()
    assert len(values) == 500 - 14
    assert values.between(0, 100).all()


def test_bollinger_bands_by_hand():
    # Window 3 over 1, 2, 3: mean 2, population std = sqrt(((1-2)^2 + 0 + (3-2)^2) / 3)
    #   = sqrt(2/3) = 0.816497, so upper = 2 + 2*0.816497 = 3.632993, lower = 0.367007.
    # Window over 2, 3, 4 is the same shape shifted by 1.
    bands = bollinger_bands(series(1, 2, 3, 4), window=3, num_std=2)
    assert bands.iloc[:2].isna().all().all()
    assert bands.loc[2].tolist() == pytest.approx([2.0, 3.632993, 0.367007], abs=1e-6)
    assert bands.loc[3].tolist() == pytest.approx([3.0, 4.632993, 1.367007], abs=1e-6)


def test_compute_features_keeps_tickers_separate():
    days = pd.bdate_range("2024-01-02", periods=30).date
    a = pd.DataFrame({"ticker": "AAA", "trade_date": days, "adj_close": np.linspace(10, 40, 30)})
    b = pd.DataFrame({"ticker": "BBB", "trade_date": days, "adj_close": np.full(30, 500.0)})
    # Interleave the rows to make sure the function sorts and groups itself.
    mixed = pd.concat([a, b]).sample(frac=1, random_state=1)

    result = compute_features(mixed)

    assert len(result) == 60
    bbb = result[result["ticker"] == "BBB"].reset_index(drop=True)
    assert bbb["trade_date"].tolist() == list(days)
    # BBB never moves; if AAA's prices leaked in, these would not hold.
    assert math.isnan(bbb.loc[0, "daily_return"])
    assert bbb["daily_return"].iloc[1:].eq(0).all()
    assert bbb["rsi_14"].dropna().eq(50).all()
    assert bbb["bb_upper"].dropna().eq(500).all()
    # Warm-up rows exist with NULL features rather than being dropped.
    assert bbb["volatility_20d"].isna().sum() == 20  # first return is NaN, then 19 more
    assert bbb["bb_middle"].isna().sum() == 19


def test_compute_features_on_empty_input():
    empty = pd.DataFrame(columns=["ticker", "trade_date", "adj_close"])
    assert compute_features(empty).empty
