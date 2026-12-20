"""Check the stored data after a load: python -m quantstream.checks [--tickers AAPL]

The pipeline can finish without an error and still leave bad data behind, for
example if the source quietly stops publishing new days. This reads the tables
back and exits with code 1 if something is wrong.
"""

import argparse
import logging
import sys
from datetime import date, datetime

from quantstream import db
from quantstream.config import Settings, parse_tickers, setup_logging
from quantstream.fetch import NEW_YORK

log = logging.getLogger("quantstream.checks")

# A normal weekend leaves a 3-day gap and a long weekend 4, so 5 means a missed day.
MAX_AGE_DAYS = 5


def check_ticker(conn, ticker: str, today: date) -> list[str]:
    """Problems found for one ticker. An empty list means the data is fine."""
    rows, last_day = conn.execute(
        "SELECT count(*), max(trade_date) FROM prices WHERE ticker = %s", (ticker,)
    ).fetchone()
    if rows == 0:
        return ["no prices stored"]

    problems = []
    age = (today - last_day).days
    if age > MAX_AGE_DAYS:
        problems.append(f"latest price is from {last_day}, {age} days ago")

    without_features = conn.execute(
        """
        SELECT count(*) FROM prices p
        LEFT JOIN features f USING (ticker, trade_date)
        WHERE p.ticker = %s AND f.ticker IS NULL
        """,
        (ticker,),
    ).fetchone()[0]
    if without_features:
        problems.append(f"{without_features} price row(s) have no features")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the stored prices and features.")
    parser.add_argument("--tickers", help="comma-separated, overrides TICKERS")
    args = parser.parse_args(argv)

    setup_logging()
    settings = Settings()
    tickers = parse_tickers(args.tickers) if args.tickers else settings.tickers
    today = datetime.now(NEW_YORK).date()

    failed = False
    with db.connect(settings.database_url) as conn:
        for ticker in tickers:
            problems = check_ticker(conn, ticker, today)
            for problem in problems:
                log.error("%s: %s", ticker, problem)
            if not problems:
                log.info("%s: ok", ticker)
            failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
