"""Run the QuantStream pipeline after every trading day.

For each ticker: load, then check the stored data. Each ticker is its own pair
of tasks, so one bad symbol fails on its own and can be retried on its own.

The tasks call the same commands a person would. Airflow decides when they run
and what happens if they fail; the pipeline doesn't know Airflow exists.
"""

import os
from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import Param, dag, task, task_group

DEFAULT_TICKERS = [
    t.strip().upper()
    for t in os.environ.get("TICKERS", "AAPL,MSFT,NVDA,JPM,SPY").split(",")
    if t.strip()
]

# The pipeline has its own virtualenv in the image, so its pandas version and
# Airflow's can't conflict.
PYTHON = "/opt/quantstream/venv/bin/python"


@dag(
    schedule="30 17 * * 1-5",  # 17:30 New York time, 90 minutes after the close
    start_date=pendulum.datetime(2026, 12, 1, tz="America/New_York"),
    # Every run downloads the full history, so replaying missed days adds nothing.
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=1),
        "retry_exponential_backoff": True,
        "execution_timeout": timedelta(minutes=10),
    },
    params={
        "tickers": Param(
            DEFAULT_TICKERS,
            type="array",
            items={"type": "string", "pattern": r"^[A-Z0-9.^=-]+$"},
            description="Tickers to load. Change this to run a few by hand.",
        )
    },
    tags=["quantstream"],
    doc_md=__doc__,
)
def quantstream_daily():
    @task
    def list_tickers(params: dict) -> list[str]:
        return params["tickers"]

    @task_group
    def process(ticker: str):
        # The ticker goes in as an environment variable, never pasted into the
        # command, so a strange value can't run as shell code.
        common = {
            "env": {"TICKER": ticker, "PYTHONPATH": "/opt/quantstream/src"},
            "append_env": True,
            "map_index_template": "{{ task.env['TICKER'] }}",
        }
        load = BashOperator(
            task_id="load",
            bash_command=f'{PYTHON} -m quantstream.pipeline --tickers "$TICKER"',
            max_active_tis_per_dag=1,  # one download at a time: Yahoo has rate limits
            **common,
        )
        check = BashOperator(
            task_id="check",
            bash_command=f'{PYTHON} -m quantstream.checks --tickers "$TICKER"',
            retries=0,  # the same data would fail the same way again
            **common,
        )
        load >> check

    process.expand(ticker=list_tickers())


quantstream_daily()
