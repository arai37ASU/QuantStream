# QuantStream

A daily market-data pipeline. It downloads historical prices for a list of tickers
from Yahoo Finance, validates them, stores them in a TimescaleDB hypertable, and
computes technical features (returns, volatility, RSI, Bollinger Bands) into a
second table. It is safe to re-run: a second run on the same day changes nothing.
The whole stack starts with one `docker compose` command. The AWS setup (one EC2
instance and an S3 bucket) is written in Terraform and tested without an AWS
account. It hasn't been deployed, to avoid the running cost.

Built with Python 3.12, pandas, PostgreSQL 17 with TimescaleDB, psycopg 3, Docker
Compose, Airflow, pytest, Terraform and GitHub Actions.

## Architecture

```mermaid
flowchart LR
    Y[Yahoo Finance<br/>via yfinance] -->|daily bars| F[fetch.py<br/>download + normalize]
    F -->|untouched copy| R[(raw files<br/>data/raw or S3)]
    F --> V[clean.py<br/>validate, find gaps]
    V -->|rejected rows| L[logs]
    V -->|clean rows| P[(prices<br/>hypertable)]
    P -->|full history<br/>per ticker| X[features.py<br/>returns, vol, RSI, bands]
    X --> T[(features<br/>hypertable)]
```

For each ticker, `pipeline.py` runs these steps:

1. **Download** daily bars from 2018 (configurable) up to the last finished trading day.
2. **Save the raw response** to `data/raw/prices/date=YYYY-MM-DD/TICKER.csv`, and to S3 under the same key when `S3_BUCKET` is set.
3. **Normalize** the yfinance layout into our columns, and **validate**: bad rows are dropped and logged with a reason.
4. **Upsert** the clean rows into `prices`.
5. **Reload the ticker's full price history** from the database and compute features.
6. **Upsert** the features into `features`.

One ticker failing (bad symbol, network error) is logged and doesn't stop the
others. The process exits with code 1 if any ticker failed, so a scheduler can alert on it.

### Tables

| Table | Key | Columns |
| --- | --- | --- |
| `prices` | `(ticker, trade_date)` | open, high, low, close, adj_close, volume, source, ingested_at, updated_at |
| `features` | `(ticker, trade_date)` | adj_close, daily_return, volatility_20d, rsi_14, bb_middle, bb_upper, bb_lower, computed_at |

Both are TimescaleDB hypertables partitioned on `trade_date`, in chunks of about a
year. Every price row has a feature row. During the warm-up period (for example
the first 19 days of a 20-day window), the features are NULL rather than
dropped or guessed.

### Features

All features use the adjusted close, which removes the artificial jumps that
stock splits and dividends cause in the raw close.

| Feature | Definition |
| --- | --- |
| `daily_return` | `adj_close_t / adj_close_{t-1} - 1` |
| `volatility_20d` | sample standard deviation of the last 20 daily returns, times sqrt(252) to annualize |
| `rsi_14` | 14-day Relative Strength Index with Wilder's smoothing (first average is a simple mean, then `avg = (prev * 13 + today) / 14`) |
| `bb_middle` / `bb_upper` / `bb_lower` | 20-day simple moving average, plus and minus 2 population standard deviations |

## Running it

You need Docker Desktop (or Docker Engine with the Compose plugin).

```bash
cp .env.example .env        # optional: change tickers, start date, password
docker compose up --build   # starts TimescaleDB, waits for it, runs the pipeline once
```

The pipeline container exits when it's done. The database keeps running (on
host port 5433) and keeps its data in a Docker volume. To run again:

```bash
docker compose run --rm pipeline
docker compose run --rm pipeline python -m quantstream.pipeline --tickers AAPL,TSLA --start 2024-01-01
```

To open a SQL prompt:

```bash
docker compose exec db psql -U quantstream
```

A first run with the default five tickers loads 2,253 rows per ticker (2018
through yesterday). The log looks like this:

```
INFO    quantstream.pipeline: run start: 5 tickers AAPL,MSFT,NVDA,JPM,SPY, 2018-01-01 to 2026-12-18 (exclusive)
INFO    quantstream.pipeline: AAPL: downloaded 2253 rows, saved /app/data/raw/prices/date=2026-12-18/AAPL.csv
INFO    quantstream.pipeline: AAPL: prices 2253 inserted, 0 updated, 0 unchanged
INFO    quantstream.pipeline: AAPL: features 2253 inserted, 0 updated, 0 unchanged
...
INFO    quantstream.pipeline: run finished: 5 ok
```

A second run the same day:

```
INFO    quantstream.pipeline: AAPL: prices 0 inserted, 0 updated, 2253 unchanged
INFO    quantstream.pipeline: AAPL: features 0 inserted, 0 updated, 2253 unchanged
```

A bad ticker:

```
ERROR   quantstream.pipeline: NOTAREALTICKERXYZ: failed
RuntimeError: source returned no rows (unknown or delisted ticker?)
ERROR   quantstream.pipeline: run finished: 1 ok, 1 failed (NOTAREALTICKERXYZ)
```

### Scheduling with Airflow

Airflow is optional and starts only when asked for. It needs about 1 GB of memory.

```bash
docker compose --profile airflow up -d --build airflow
docker compose exec airflow airflow dags unpause quantstream_daily
```

Open http://localhost:8080. There is no login, so the port is only reachable from
your own machine. To stop it, keeping its history:

```bash
docker compose --profile airflow stop airflow airflow-db
```

The `quantstream_daily` workflow runs at 17:30 New York time on weekdays. For each
ticker it runs two tasks:

1. **load** runs the pipeline for that ticker. It retries twice, waiting longer each time.
2. **check** reads the tables back (`quantstream/checks.py`). It fails if the latest
   price is more than 5 days old or any price row has no features.

To load other tickers by hand, choose Trigger in the UI and edit the list.

This is a run with one made-up ticker. It failed after three attempts and the run is
marked as failed, but SPY still loaded and passed its check:

![Airflow run with one failed ticker and one successful ticker](docs/images/airflow-failed-run.jpg)

### Running without Docker for the pipeline

The database still needs Docker (`docker compose up -d db`). The Python side can run locally:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt -e .
.venv/bin/python -m quantstream.pipeline
```

Configuration comes from environment variables, with defaults for local runs:
`DATABASE_URL`, `TICKERS`, `START_DATE`, `DATA_DIR`, `S3_BUCKET`, `LOG_LEVEL`.

## Tests

```bash
docker compose up -d db
.venv/bin/pytest            # or: docker compose run --rm pipeline pytest
```

There are 46 pipeline tests, in six files:

- `tests/test_features.py`: each feature on small inputs with hand-calculated
  answers (written in the test comments so they can be checked by hand), plus
  edge cases. For example, RSI is 100 with only gains and 50 on a flat price.
  One test checks that two tickers' histories don't leak into each other's windows.
- `tests/test_upsert.py`: upsert behaviour against a real TimescaleDB. Re-running
  a batch inserts nothing and rewrites nothing. A changed value updates in place.
  Overlapping batches insert only new dates. NULLs compare as equal. Float noise
  from the source doesn't count as a change. A batch with duplicate keys fails
  cleanly.
- `tests/test_clean.py`: each validation rule, gap detection across weekends and
  holidays, normalization of the yfinance layout, and leaving out today's
  in-progress bar.
- `tests/test_pipeline.py`: the whole per-ticker flow twice, with a fake download
  that contains a bad row and a missing week. It checks the row counts, the raw
  file and the log messages.
- `tests/test_s3.py`: uploads against an in-memory S3 (moto). The object matches
  the local file, a re-run overwrites it instead of adding a second one, and a
  failed upload is logged without stopping the database load.
- `tests/test_checks.py`: the data checks find stale prices and missing features,
  and don't complain about a long weekend.

Four more tests in `orchestration/tests/` check the Airflow workflow: task order,
retries, no overlapping runs, and that tickers are never pasted into a shell
command. They run inside the Airflow image:

```bash
docker compose --profile airflow run --rm --no-deps airflow \
  bash -c "cd /opt/airflow && python -m pytest -p no:cacheprovider tests"
```

The database tests use a separate `quantstream_test` database (created by
`sql/init/`) and skip themselves if no database is reachable. The pure
calculation tests still run on a machine without Docker.

GitHub Actions (`.github/workflows/ci.yml`) runs on every push to `main` and every
pull request. One job builds the image and runs all the tests against a real
TimescaleDB, where a missing database fails the build instead of skipping. The
others test the Airflow workflow, check the Terraform code and lint the deploy scripts.

## Example queries

`sql/example_queries.sql` has eight queries. Run them all with:

```bash
docker compose exec -T db psql -U quantstream < sql/example_queries.sql
```

Latest signal per ticker (`band_position`: 0 = lower Bollinger band, 1 = upper):

```sql
SELECT DISTINCT ON (ticker)
       ticker, trade_date, round(adj_close::numeric, 2) AS adj_close,
       round(rsi_14::numeric, 1) AS rsi_14,
       round(((adj_close - bb_lower) / nullif(bb_upper - bb_lower, 0))::numeric, 2) AS band_position,
       round(volatility_20d::numeric, 3) AS vol_20d
FROM features
ORDER BY ticker, trade_date DESC;
```

```
 ticker | trade_date | adj_close | rsi_14 | band_position | vol_20d
--------+------------+-----------+--------+---------------+---------
 AAPL   | 2026-12-17 |    328.73 |   35.2 |          0.06 |   0.204
 JPM    | 2026-12-17 |    300.90 |   37.2 |          0.24 |   0.257
 MSFT   | 2026-12-17 |    439.20 |   37.2 |          0.24 |   0.372
 NVDA   | 2026-12-17 |    137.77 |   43.9 |          0.47 |   1.443
 SPY    | 2026-12-17 |    719.14 |   48.0 |          0.53 |   0.305
```

Monthly bars with TimescaleDB's `time_bucket`, `first()` and `last()`:

```sql
SELECT ticker,
       time_bucket('1 month', trade_date) AS month,
       round(first(open, trade_date)::numeric, 2) AS open,
       round(max(high)::numeric, 2)               AS high,
       round(min(low)::numeric, 2)                AS low,
       round(last(close, trade_date)::numeric, 2) AS close,
       sum(volume)                                AS volume
FROM prices
WHERE ticker = 'AAPL' AND trade_date >= '2026-07-01'
GROUP BY ticker, month
ORDER BY month;
```

Yearly return and volatility, compounded from daily returns:

```sql
SELECT ticker,
       extract(year FROM trade_date)::int                               AS year,
       round((100 * (exp(sum(ln(1 + daily_return))) - 1))::numeric, 1) AS return_pct,
       round((100 * stddev_samp(daily_return) * sqrt(252))::numeric, 1) AS volatility_pct
FROM features
WHERE daily_return IS NOT NULL AND trade_date >= '2024-01-01'
GROUP BY ticker, year
ORDER BY ticker, year;
```

This query doubles as a sanity check on the data: it gives 30.7% for AAPL in
2024 and 24.9% for SPY, close to their published total returns for that year.
That's expected, because adjusted close includes dividends.

The other queries cover RSI overbought/oversold counts, Bollinger breakouts,
correlation with SPY, data freshness per ticker, and the hypertable's chunks.

## Design decisions

**Store the raw response before touching it.** Every download is written as-is
to `data/raw` (and S3). If a cleaning rule or feature definition changes later,
the tables can be rebuilt from those files without calling the API again, and
there is a record of exactly what the source sent.

**Upsert through a staging table.** Each batch is loaded with `COPY` into a
temporary table, then merged with one
`INSERT ... SELECT ... ON CONFLICT (ticker, trade_date) DO UPDATE ... WHERE <changed>`.
`COPY` is the fastest way to bulk-load Postgres, and one set-based statement is
simpler and faster than a round trip per row. The `WHERE` clause means unchanged
rows are not rewritten, so `updated_at` shows when a value really changed. The
row count of that statement, together with a count of keys that already
existed, splits each batch into inserted, updated and unchanged.

**Compare floats with a tolerance.** The first re-run reported about 1,500
"updated" rows per ticker, although nothing had changed. Measuring the
difference showed that Yahoo recomputes adjusted prices on every request with
float32-level noise: at most 7.6e-7 relative, and only in `adj_close`.
Exact comparison treated that noise as a change and rewrote most rows on every
run, along with every feature row computed from them. Floats now count as
changed only if they move by more than 1e-5 of their size: on a $250 stock
that's a quarter of a cent, while a real dividend restatement is around 1e-3.
There's a test for both cases.

**Download the full history every run, not just new days.** Adjusted prices for
old dates change whenever a dividend or split happens, because the adjustment
applies backwards. An incremental "fetch since last date" load would leave the
old adjusted prices stale. For five tickers the full download is about 2,250
rows each and takes under a second, and the upsert keeps the database writes
down to what actually changed. At a much larger scale (minute bars, thousands
of symbols) I would store unadjusted prices plus a corporate-actions table and
apply adjustments at query time.

**Compute features from the database, not from the batch.** After the upsert,
the pipeline reloads the ticker's full stored history and recomputes. Rolling
windows near the start of a batch then have the earlier days they need, and
the features always match what's in `prices`.

**Don't invent missing data.** Bad rows are removed with a logged reason:
missing close, non-positive price, high below low, open or close outside the
day's range, negative volume, future date, duplicate date. Missing days are not
forward-filled. A gap longer than 4 calendar days (longer than any weekend plus
a holiday) is logged as a warning. Returns are measured against the previous
stored day, so the log is where to look if a return spans a gap. Large price
moves are not rejected: a 30% day can be real, and the volume usually confirms
it (NVDA has several in this dataset).

**Leave out today's bar until the market has closed.** Before 16:30 New York
time, yfinance returns an in-progress bar for today. The pipeline only asks for
dates up to yesterday until then, so features are never computed on a partial day.

**Population vs sample standard deviation.** Bollinger Bands use the population
standard deviation (ddof=0), as in Bollinger's definition. Volatility uses the
sample standard deviation (ddof=1), the usual estimator for a sample. The
difference is small at n=20, but it's a deliberate choice, not an accident.

**RSI as an explicit loop.** pandas' `ewm(alpha=1/14)` starts the average from
the first value, while Wilder's method starts from the simple mean of the first
14 changes, so the two give different numbers for a while. A short loop matches
the textbook definition exactly and can be checked by hand (the test does this).
For daily data the speed difference doesn't matter.

**TimescaleDB rather than plain Postgres.** The data is append-mostly time series
keyed by time. Hypertables partition it into time chunks automatically, so queries
on a date range only touch the relevant chunks. It also adds functions like
`time_bucket`, `first` and `last` for resampling. At this data size, plain
Postgres would be fast too. The reason for TimescaleDB is that the same schema
keeps working as the data grows to minute bars, and it supports compression and
retention policies when they're needed. It's still Postgres, so all the usual
SQL and tools work.

**The pipeline applies the schema itself.** Every statement in `sql/schema.sql`
is idempotent (`IF NOT EXISTS`, `if_not_exists => TRUE`), and the pipeline runs
it on start. A fresh database, local or on EC2, works without a separate
migration step. A project with frequent schema changes would use a migration
tool (Alembic, Flyway) instead.

**A batch job, not a service.** The pipeline container runs once and exits, with
`restart: "no"`. Scheduling belongs to Airflow or cron, which already handle timing
and keep the job simple.

**Airflow calls the pipeline; the pipeline doesn't know about Airflow.** The tasks
run the same commands a person would, so the pipeline still works and can be tested
without Airflow. Its packages sit in a separate virtualenv inside the Airflow image,
so the two can't fight over the pandas version. Missed days aren't replayed
(`catchup=False`), because every run downloads the full history anyway. Downloads run
one at a time to stay within Yahoo's rate limits.

**Airflow on the laptop, cron in the AWS design.** Airflow used about 1 GB of memory
here, which is all a t3.micro has. For one small job on that server, cron is enough.
Airflow adds retries per ticker, run history and a UI.

## AWS design

The design: one t3.micro EC2 instance runs the same compose stack, cron triggers
the pipeline at 22:30 UTC on weekdays, raw files and weekly database dumps go to S3
through an IAM role (no stored keys), and an S3 lifecycle rule expires old files. RDS isn't used because it doesn't offer the
TimescaleDB extension. [docs/aws.md](docs/aws.md) covers the cost, a budget alert, deployment and teardown.

**Status: tested, not deployed.** It would cost about $13 a month to keep running.
`infra/terraform` describes every resource, and `terraform test` checks it against a
mocked AWS provider, so it needs no account. The tests check that:

- the server's role can only upload, and only under `raw/` and `backups/` in its own bucket
- the bucket blocks public access and expires old files
- SSH is open to one address only, and opening it to the internet is rejected
- the server requires IMDSv2 and stays on the small instance type

```bash
docker run --rm -v "$PWD:/w" -w /w/infra/terraform hashicorp/terraform:1.9.8 init -backend=false
docker run --rm -v "$PWD:/w" -w /w/infra/terraform hashicorp/terraform:1.9.8 test
```

A mocked provider can't show that AWS would accept every setting or that the server
would boot correctly. Only a real deployment would.

## Project layout

```
docker-compose.yml        db (TimescaleDB) + pipeline (batch job)
Dockerfile                pipeline image
sql/schema.sql            tables and hypertables, idempotent
sql/init/                 creates the test database on first start
sql/example_queries.sql
src/quantstream/
  config.py               settings from environment variables, logging
  fetch.py                yfinance download with retries, normalization
  clean.py                validation rules, gap detection
  raw_store.py            raw files to disk and S3
  db.py                   schema, staging-table upserts, reads
  features.py             returns, volatility, RSI, Bollinger Bands
  checks.py               data checks after a load
  pipeline.py             runs the steps, CLI
tests/                    pytest suite (see Tests)
deploy/                   EC2 user data, cron, run and backup scripts, IAM and S3 policies
orchestration/            Airflow image, workflow and its tests
infra/terraform/          the AWS setup as code, with tests
.github/workflows/ci.yml  tests and infrastructure checks on every push
docs/aws.md               AWS deployment guide
```

## Limitations

- yfinance is an unofficial client for Yahoo Finance's website. It's fine for
  learning and a personal project, but it has rate limits, its output format can
  change, and Yahoo's terms don't cover commercial use. A production system
  would use a licensed data vendor. The source is isolated in `fetch.py`, so
  switching means changing one module.
- Single instance, single database: no replication or failover. The weekly dump
  to S3 is the recovery plan.
- Daily bars only. Intraday data would need a different load pattern
  (incremental, unadjusted prices plus corporate actions, as described above).
