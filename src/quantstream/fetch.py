"""Download daily bars from yfinance and put them in our column layout."""

import logging
import time
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

NEW_YORK = ZoneInfo("America/New_York")
# US equities close at 16:00 ET. Give the source 30 minutes to publish the final bar.
SESSION_FINAL_AFTER = dtime(16, 30)

PRICE_COLUMNS = ["ticker", "trade_date", "open", "high", "low", "close", "adj_close", "volume"]
SOURCE_COLUMNS = {
    "Open": "open",
    "High": "high",
    "Low": "low",
    "Close": "close",
    "Adj Close": "adj_close",
    "Volume": "volume",
}


def fetch_end_date(now: datetime | None = None) -> date:
    """Exclusive end date for the download.

    Before today's close the source returns an in-progress bar for today. We
    leave today out until the session is over so features never use a partial day.
    """
    now = now.astimezone(NEW_YORK) if now else datetime.now(NEW_YORK)
    if now.time() >= SESSION_FINAL_AFTER:
        return now.date() + timedelta(days=1)
    return now.date()


def download(ticker: str, start: date, end: date, attempts: int = 3) -> pd.DataFrame:
    """Raw yfinance frame for one ticker. Retries network errors with backoff.

    An unknown or delisted ticker comes back as an empty frame, not an error,
    so the caller has to check for that.
    """
    for attempt in range(1, attempts + 1):
        try:
            return yf.Ticker(ticker).history(
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=False,  # keep both Close and Adj Close
                actions=False,
            )
        except Exception as exc:  # yfinance raises many types; all are worth a retry
            if attempt == attempts:
                raise
            wait = 2**attempt
            log.warning("%s: download failed (%s), retry %d/%d in %ds",
                        ticker, exc, attempt, attempts - 1, wait)
            time.sleep(wait)
    raise AssertionError("unreachable")


def normalize(raw: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """yfinance layout (DatetimeIndex, 'Adj Close', ...) -> our PRICE_COLUMNS.

    The index is midnight in exchange time, so taking .date() of the local
    timestamp gives the trading date. Converting to UTC first would be wrong
    for markets east of UTC.
    """
    if raw.empty:
        return pd.DataFrame(columns=PRICE_COLUMNS)

    missing = [col for col in SOURCE_COLUMNS if col not in raw.columns]
    if missing:
        raise ValueError(f"{ticker}: source data is missing columns {missing}")

    df = raw[list(SOURCE_COLUMNS)].rename(columns=SOURCE_COLUMNS)
    df.insert(0, "trade_date", [ts.date() for ts in pd.DatetimeIndex(raw.index)])
    df.insert(0, "ticker", ticker)
    return df.reset_index(drop=True)[PRICE_COLUMNS]
