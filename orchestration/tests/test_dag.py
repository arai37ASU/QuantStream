"""Check the workflow's structure. Runs inside the Airflow image, needs no database."""

import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dags"))

from quantstream_daily import quantstream_daily  # noqa: E402

dag = quantstream_daily()


def test_load_runs_before_check():
    assert set(dag.task_ids) == {"list_tickers", "process.load", "process.check"}
    assert dag.get_task("process.load").upstream_task_ids == {"list_tickers"}
    assert "process.load" in dag.get_task("process.check").upstream_task_ids


def test_runs_do_not_overlap_or_backfill():
    assert dag.catchup is False
    assert dag.max_active_runs == 1


def test_downloads_retry_but_checks_do_not():
    load = dag.get_task("process.load")
    assert load.retries == 2
    assert load.execution_timeout == timedelta(minutes=10)
    assert dag.get_task("process.check").retries == 0


def test_ticker_is_not_pasted_into_the_shell_command():
    for name in ("process.load", "process.check"):
        command = dag.get_task(name).bash_command
        assert '"$TICKER"' in command
        assert "{{" not in command
