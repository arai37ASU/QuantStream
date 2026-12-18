"""Validation rules for daily bars, and detection of missing trading days.

Bad rows are removed and returned separately with a reason, so the pipeline
can log exactly what it threw away. Nothing is invented: a missing day stays
missing rather than being forward-filled in the raw table.
"""

from datetime import date

import pandas as pd

# A normal market gap is at most 4 calendar days (Friday -> Tuesday over a
# Monday holiday). Anything longer is worth a warning.
MAX_NORMAL_GAP_DAYS = 4

PRICE_FIELDS = ["open", "high", "low", "close", "adj_close"]


def validate(df: pd.DataFrame, today: date | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split bars into (clean, rejected). `rejected` has a `reason` column.

    Rules, checked in this order (a row gets the first reason that applies):
      duplicate_date   same ticker and date seen again; the last one is kept
      future_date      date after today
      missing_close    close or adj_close is null
      non_positive     any price <= 0
      high_below_low   high < low
      outside_range    open or close outside [low, high]
      negative_volume  volume < 0
    """
    today = today or date.today()
    df = df.copy()
    for col in PRICE_FIELDS + ["volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    reason = pd.Series(pd.NA, index=df.index, dtype="object")

    def flag(mask: pd.Series, name: str) -> None:
        reason[mask.fillna(False) & reason.isna()] = name

    flag(df.duplicated(["ticker", "trade_date"], keep="last"), "duplicate_date")
    flag(df["trade_date"] > today, "future_date")
    flag(df["close"].isna() | df["adj_close"].isna(), "missing_close")
    flag((df[PRICE_FIELDS] <= 0).any(axis=1), "non_positive")
    flag(df["high"] < df["low"], "high_below_low")
    # Comparisons with NaN are False, so a missing open/high/low never triggers these.
    # The small tolerance avoids rejecting rows over float rounding in the source.
    tol = 1e-6
    flag((df["open"] < df["low"] - tol) | (df["open"] > df["high"] + tol)
         | (df["close"] < df["low"] - tol) | (df["close"] > df["high"] + tol), "outside_range")
    flag(df["volume"] < 0, "negative_volume")

    bad = reason.notna()
    rejected = df[bad].assign(reason=reason[bad])
    clean = df[~bad].sort_values(["ticker", "trade_date"]).reset_index(drop=True)
    # Volume can be legitimately missing; store it as a nullable integer.
    clean["volume"] = clean["volume"].round().astype("Int64")
    return clean, rejected.reset_index(drop=True)


def find_gaps(trade_dates: pd.Series, max_days: int = MAX_NORMAL_GAP_DAYS) -> list[tuple[date, date]]:
    """Pairs of consecutive trading dates more than `max_days` calendar days apart."""
    dates = pd.Series(sorted(pd.to_datetime(trade_dates).unique()))
    gaps = dates.diff().dt.days
    return [
        (dates[i - 1].date(), dates[i].date())
        for i in gaps.index
        if pd.notna(gaps[i]) and gaps[i] > max_days
    ]
