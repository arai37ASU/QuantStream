"""Technical features computed from adjusted close prices.

Every function takes one ticker's prices, oldest first, and returns a Series
aligned to the input. Early rows that don't have enough history are NaN
rather than a guess.

Adjusted close is used everywhere because it removes the artificial jumps
caused by stock splits and dividends; raw close would show a 75% "loss" on
the day of a 4-for-1 split.
"""

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 252


def daily_returns(prices: pd.Series) -> pd.Series:
    """Simple return versus the previous row: p_t / p_{t-1} - 1.

    "Previous row" is the previous stored trading day. If a day is missing, the
    return covers the gap; the pipeline logs such gaps.
    """
    return prices.pct_change(fill_method=None)


def rolling_volatility(returns: pd.Series, window: int = 20) -> pd.Series:
    """Annualized standard deviation of daily returns over `window` days.

    Uses the sample standard deviation (ddof=1), the usual choice for an
    estimate from a sample, scaled by sqrt(252) to an annual figure.
    """
    return returns.rolling(window, min_periods=window).std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR)


def rsi(prices: pd.Series, period: int = 14) -> pd.Series:
    """Relative Strength Index with Wilder's smoothing.

    1. Price changes are split into gains and losses (both positive numbers).
    2. The first average gain/loss is the simple mean of the first `period` changes.
    3. After that: avg = (previous avg * (period - 1) + today's value) / period.
    4. RSI = 100 - 100 / (1 + avg_gain / avg_loss).

    Written as a plain loop because Wilder's seed (a simple mean) differs from
    pandas' ewm(); a loop is easy to check by hand and fast enough for daily data.
    Edge cases: no losses -> 100; no gains and no losses (flat price) -> 50.
    """
    values = prices.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    if len(values) <= period:
        return pd.Series(out, index=prices.index)

    changes = np.diff(values)
    gains = np.clip(changes, 0, None)
    losses = np.clip(-changes, 0, None)

    avg_gain = gains[:period].mean()
    avg_loss = losses[:period].mean()
    # changes[i] is the move into day i + 1, so the first RSI lands on day `period`.
    out[period] = _rsi_value(avg_gain, avg_loss)
    for i in range(period, len(changes)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out[i + 1] = _rsi_value(avg_gain, avg_loss)
    return pd.Series(out, index=prices.index)


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0:
        return 50.0 if avg_gain == 0 else 100.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def bollinger_bands(prices: pd.Series, window: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    """Middle band = `window`-day simple moving average; upper/lower = middle +/- num_std * std.

    Uses the population standard deviation (ddof=0), as in John Bollinger's
    definition. This is deliberately different from the volatility feature.
    """
    middle = prices.rolling(window, min_periods=window).mean()
    std = prices.rolling(window, min_periods=window).std(ddof=0)
    return pd.DataFrame({
        "bb_middle": middle,
        "bb_upper": middle + num_std * std,
        "bb_lower": middle - num_std * std,
    })


def compute_features(prices: pd.DataFrame) -> pd.DataFrame:
    """Feature rows for a frame with columns ticker, trade_date, adj_close.

    The frame may hold several tickers; each is computed separately so one
    ticker's history never leaks into another's rolling windows.
    """
    parts = []
    for _, group in prices.sort_values(["ticker", "trade_date"]).groupby("ticker", sort=False):
        group = group.reset_index(drop=True)
        close = group["adj_close"].astype(float)
        returns = daily_returns(close)
        part = group[["ticker", "trade_date", "adj_close"]].copy()
        part["daily_return"] = returns
        part["volatility_20d"] = rolling_volatility(returns, 20)
        part["rsi_14"] = rsi(close, 14)
        parts.append(pd.concat([part, bollinger_bands(close, 20, 2.0)], axis=1))

    if not parts:
        return pd.DataFrame(columns=["ticker", "trade_date", "adj_close", "daily_return",
                                     "volatility_20d", "rsi_14", "bb_middle", "bb_upper",
                                     "bb_lower"])
    return pd.concat(parts, ignore_index=True)
