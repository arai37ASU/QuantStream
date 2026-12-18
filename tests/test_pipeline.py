"""The whole per-ticker flow, with the network call replaced by a fixed frame."""

import logging
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantstream import fetch, pipeline
from quantstream.config import Settings

pytestmark = pytest.mark.db


def fake_download(ticker, start, end, attempts=3):
    days = pd.bdate_range("2024-01-02", periods=40)
    days = days[(days < "2024-01-22") | (days > "2024-01-26")]  # drop a full week
    closes = np.linspace(100, 140, len(days))
    raw = pd.DataFrame({
        "Open": closes, "High": closes + 1, "Low": closes - 1,
        "Close": closes, "Adj Close": closes, "Volume": 1_000,
    }, index=days.tz_localize("America/New_York"))
    raw.iloc[5, raw.columns.get_loc("Close")] = -1.0  # one bad row
    return raw


def test_rerun_is_idempotent_and_logs_problems(conn, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(fetch, "download", fake_download)
    settings = Settings(tickers=["TEST"], data_dir=tmp_path, s3_bucket="")
    caplog.set_level(logging.INFO)

    pipeline.process_ticker(conn, "TEST", settings, end=date(2024, 3, 1), run_date=date(2024, 3, 1))
    pipeline.process_ticker(conn, "TEST", settings, end=date(2024, 3, 1), run_date=date(2024, 3, 1))

    prices = conn.execute("SELECT count(*) FROM prices").fetchone()[0]
    feats = conn.execute("SELECT count(*) FROM features").fetchone()[0]
    assert prices == 35 - 1          # 40 weekdays - 5 missing - 1 rejected
    assert feats == prices           # one feature row per price row
    assert (tmp_path / "raw/prices/date=2024-03-01/TEST.csv").exists()

    messages = caplog.text
    assert "rejected 1 row(s) for non_positive" in messages
    assert "no data between 2024-01-19 and 2024-01-29" in messages
    assert "prices 0 inserted, 0 updated, 34 unchanged" in messages
    assert "features 0 inserted, 0 updated, 34 unchanged" in messages
