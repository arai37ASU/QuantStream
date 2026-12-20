"""S3 uploads, against an in-memory S3 (moto). No AWS account or network needed."""

import logging
from datetime import date

import boto3
import pytest
from moto import mock_aws
from test_pipeline import fake_download

from quantstream import fetch, pipeline, raw_store
from quantstream.config import Settings

BUCKET = "quantstream-test"
RUN_DATE = date(2024, 3, 1)
KEY = "raw/prices/date=2024-03-01/TEST.csv"


@pytest.fixture
def s3(monkeypatch):
    # Fake credentials, so a mistake here could never reach a real account.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        yield boto3.client("s3")


def stored_prices(conn) -> int:
    return conn.execute("SELECT count(*) FROM prices").fetchone()[0]


def test_s3_object_matches_local_file(s3, tmp_path):
    s3.create_bucket(Bucket=BUCKET)
    path = raw_store.save_local(fake_download("TEST", None, None), "TEST", RUN_DATE, tmp_path)

    raw_store.upload_to_s3(path, BUCKET, raw_store.raw_key("TEST", RUN_DATE))

    assert s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read() == path.read_bytes()


@pytest.mark.db
def test_rerun_overwrites_the_same_object(conn, s3, monkeypatch, tmp_path):
    s3.create_bucket(Bucket=BUCKET)
    monkeypatch.setattr(fetch, "download", fake_download)
    settings = Settings(tickers=["TEST"], data_dir=tmp_path, s3_bucket=BUCKET)

    for _ in range(2):
        pipeline.process_ticker(conn, "TEST", settings, end=RUN_DATE, run_date=RUN_DATE)

    assert [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]] == [KEY]


@pytest.mark.db
def test_failed_upload_does_not_stop_the_load(conn, s3, monkeypatch, tmp_path, caplog):
    # The bucket was never created, so the upload fails.
    monkeypatch.setattr(fetch, "download", fake_download)
    settings = Settings(tickers=["TEST"], data_dir=tmp_path, s3_bucket=BUCKET)
    caplog.set_level(logging.ERROR)

    pipeline.process_ticker(conn, "TEST", settings, end=RUN_DATE, run_date=RUN_DATE)

    assert "S3 upload failed" in caplog.text
    assert stored_prices(conn) == 34
    assert (tmp_path / KEY).exists()
