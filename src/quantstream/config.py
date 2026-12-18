"""Settings read from environment variables, with defaults for local runs."""

import logging
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "sql" / "schema.sql"

DEFAULT_TICKERS = "AAPL,MSFT,NVDA,JPM,SPY"


def parse_tickers(raw: str) -> list[str]:
    """'aapl, msft,,SPY' -> ['AAPL', 'MSFT', 'SPY'], keeping order, no duplicates."""
    tickers = []
    for part in raw.split(","):
        ticker = part.strip().upper()
        if ticker and ticker not in tickers:
            tickers.append(ticker)
    return tickers


@dataclass
class Settings:
    database_url: str = field(
        default_factory=lambda: os.environ.get(
            "DATABASE_URL",
            "postgresql://quantstream:quantstream@localhost:5433/quantstream",
        )
    )
    tickers: list[str] = field(
        default_factory=lambda: parse_tickers(os.environ.get("TICKERS", DEFAULT_TICKERS))
    )
    start_date: date = field(
        default_factory=lambda: date.fromisoformat(os.environ.get("START_DATE", "2018-01-01"))
    )
    # Raw files go under data_dir/raw/..., mirroring their S3 keys.
    data_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("DATA_DIR", PROJECT_ROOT / "data"))
    )
    s3_bucket: str = field(default_factory=lambda: os.environ.get("S3_BUCKET", ""))


def setup_logging() -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    # yfinance and boto are chatty at INFO; we log what matters ourselves.
    for noisy in ("yfinance", "botocore", "boto3", "urllib3", "peewee"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
