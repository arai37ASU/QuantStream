"""Keep an untouched copy of every download, locally and optionally in S3.

The raw files are the source of truth for replays: if a cleaning rule or a
feature changes, we can rebuild the tables from them without calling the API.
Layout (same locally and in S3), partitioned by run date:

    raw/prices/date=2026-12-18/AAPL.csv
"""

import logging
from datetime import date
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)


def raw_key(ticker: str, run_date: date) -> str:
    return f"raw/prices/date={run_date.isoformat()}/{ticker}.csv"


def save_local(raw: pd.DataFrame, ticker: str, run_date: date, data_dir: Path) -> Path:
    path = Path(data_dir) / raw_key(ticker, run_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw.to_csv(path)  # keep the index: it holds the source timestamps
    return path


def upload_to_s3(path: Path, bucket: str, key: str) -> None:
    """Upload with the default AWS credential chain (on EC2: the instance role).

    boto3 is imported here so local runs without AWS never need it configured.
    """
    import boto3

    boto3.client("s3").upload_file(str(path), bucket, key)
    log.info("uploaded s3://%s/%s", bucket, key)
