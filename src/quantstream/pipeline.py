"""Entry point: python -m quantstream.pipeline [--tickers AAPL,MSFT] [--start 2018-01-01]

For each ticker:
  download -> save raw file (local, optionally S3) -> validate -> upsert prices
  -> reload full price history -> compute features -> upsert features

One ticker failing doesn't stop the others. The exit code is 1 if any ticker
failed, so cron or a scheduler can alert on it.
"""

import argparse
import logging
import sys
from datetime import date

from quantstream import clean, db, features, fetch, raw_store
from quantstream.config import Settings, parse_tickers, setup_logging

log = logging.getLogger("quantstream.pipeline")


def process_ticker(conn, ticker: str, settings: Settings, end: date, run_date: date) -> None:
    raw = fetch.download(ticker, settings.start_date, end)
    if raw.empty:
        raise RuntimeError("source returned no rows (unknown or delisted ticker?)")

    path = raw_store.save_local(raw, ticker, run_date, settings.data_dir)
    log.info("%s: downloaded %d rows, saved %s", ticker, len(raw), path)
    if settings.s3_bucket:
        try:
            raw_store.upload_to_s3(path, settings.s3_bucket, raw_store.raw_key(ticker, run_date))
        except Exception as exc:
            # The database load is still worth doing; the local copy remains.
            log.error("%s: S3 upload failed, continuing: %s", ticker, exc)

    good, rejected = clean.validate(fetch.normalize(raw, ticker))
    if not rejected.empty:
        for reason, rows in rejected.groupby("reason"):
            log.warning("%s: rejected %d row(s) for %s, e.g. %s", ticker, len(rows), reason,
                        ", ".join(str(d) for d in rows["trade_date"].head(3)))
    for before, after in clean.find_gaps(good["trade_date"]):
        log.warning("%s: no data between %s and %s", ticker, before, after)

    log.info("%s: prices %s", ticker, db.upsert_prices(conn, good))

    # Recompute from the full stored history, not just this batch, so rolling
    # windows at the start of the batch have the earlier days they need.
    history = db.load_prices(conn, ticker)
    log.info("%s: features %s", ticker, db.upsert_features(conn, features.compute_features(history)))


def run(settings: Settings) -> int:
    end = fetch.fetch_end_date()
    run_date = date.today()
    log.info("run start: %d tickers %s, %s to %s (exclusive)",
             len(settings.tickers), ",".join(settings.tickers), settings.start_date, end)

    failed = []
    with db.connect(settings.database_url) as conn:
        db.apply_schema(conn)
        for ticker in settings.tickers:
            try:
                process_ticker(conn, ticker, settings, end, run_date)
            except Exception:
                log.exception("%s: failed", ticker)
                failed.append(ticker)

    ok = len(settings.tickers) - len(failed)
    if failed:
        log.error("run finished: %d ok, %d failed (%s)", ok, len(failed), ",".join(failed))
        return 1
    log.info("run finished: %d ok", ok)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load daily prices and features into TimescaleDB.")
    parser.add_argument("--tickers", help="comma-separated, overrides TICKERS")
    parser.add_argument("--start", type=date.fromisoformat, help="YYYY-MM-DD, overrides START_DATE")
    args = parser.parse_args(argv)

    setup_logging()
    settings = Settings()
    if args.tickers:
        settings.tickers = parse_tickers(args.tickers)
    if args.start:
        settings.start_date = args.start
    return run(settings)


if __name__ == "__main__":
    sys.exit(main())
