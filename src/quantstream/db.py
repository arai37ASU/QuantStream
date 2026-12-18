"""Database access: schema setup, upserts, and reads.

Upserts go through a temporary staging table:

  1. COPY the batch into a temp table (one fast bulk load).
  2. INSERT ... SELECT ... ON CONFLICT (ticker, trade_date) DO UPDATE,
     but only for rows whose values actually changed (floats: beyond a
     small relative tolerance, see _changed).

Running the same batch twice therefore leaves the table exactly as it was,
which is what makes the pipeline safe to re-run.
"""

import logging
import math
from dataclasses import dataclass

import pandas as pd
import psycopg
from psycopg import sql

from quantstream.config import SCHEMA_PATH

log = logging.getLogger(__name__)

KEY = ["ticker", "trade_date"]

PRICE_VALUES = ["open", "high", "low", "close", "adj_close", "volume"]
FEATURE_VALUES = ["adj_close", "daily_return", "volatility_20d", "rsi_14",
                  "bb_middle", "bb_upper", "bb_lower"]

# A float must move by more than this fraction of its size to count as changed.
# 1e-5 on a $250 price is $0.0025; a real dividend restatement is around 1e-3.
FLOAT_REL_TOLERANCE = 1e-5

# Temp-table column types (anything not listed is double precision). Must match sql/schema.sql.
COLUMN_TYPES = {
    "ticker": "text", "trade_date": "date", "volume": "bigint",
}


@dataclass
class UpsertResult:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0

    def __str__(self) -> str:
        return f"{self.inserted} inserted, {self.updated} updated, {self.unchanged} unchanged"


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url)


def apply_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA_PATH.read_text())
    conn.commit()


def _to_python(value):
    """pandas NaN/NA -> None so Postgres gets NULL; numpy scalars -> Python."""
    if value is None or value is pd.NA:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value.item() if hasattr(value, "item") else value


def _changed(target: sql.Identifier, col: str) -> sql.Composable:
    """SQL that is true when the incoming value of `col` differs from the stored one.

    Integers and text use IS DISTINCT FROM, which also treats NULL = NULL as equal.
    Floats count as changed only beyond a relative tolerance: Yahoo recomputes
    adjusted prices on every request with float32-level noise (we measured up to
    7.6e-7 relative), and exact comparison would rewrite most rows on every run.
    """
    c = sql.Identifier(col)
    if COLUMN_TYPES.get(col, "double precision") != "double precision":
        return sql.SQL("{t}.{c} IS DISTINCT FROM EXCLUDED.{c}").format(t=target, c=c)
    # NULL on one side only -> changed. Both NULL -> the abs() term is NULL,
    # which WHERE treats as false. Both set -> compare against the tolerance.
    return sql.SQL(
        "(({t}.{c} IS NULL) <> (EXCLUDED.{c} IS NULL)"
        " OR abs({t}.{c} - EXCLUDED.{c}) > {tol} * greatest(abs({t}.{c}), abs(EXCLUDED.{c})))"
    ).format(t=target, c=c, tol=sql.Literal(FLOAT_REL_TOLERANCE))


def _upsert(conn: psycopg.Connection, table: str, df: pd.DataFrame,
            value_cols: list[str], touched_col: str) -> UpsertResult:
    if df.empty:
        return UpsertResult()
    if df.duplicated(KEY).any():
        # Postgres would fail with "ON CONFLICT DO UPDATE command cannot affect
        # row a second time"; a clear error here is easier to debug.
        raise ValueError(f"{table}: batch has duplicate (ticker, trade_date) keys")

    cols = KEY + value_cols
    stage = sql.Identifier(f"stage_{table}")
    target = sql.Identifier(table)
    col_list = sql.SQL(", ").join(map(sql.Identifier, cols))

    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE TEMP TABLE {} ({}) ON COMMIT DROP").format(
            stage,
            sql.SQL(", ").join(
                sql.SQL("{} {}").format(sql.Identifier(c),
                                        sql.SQL(COLUMN_TYPES.get(c, "double precision")))
                for c in cols
            ),
        ))

        with cur.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(stage, col_list)) as copy:
            for row in df[cols].itertuples(index=False):
                copy.write_row([_to_python(v) for v in row])

        cur.execute(sql.SQL(
            "SELECT count(*) FROM {} s JOIN {} t USING (ticker, trade_date)"
        ).format(stage, target))
        existing = cur.fetchone()[0]

        # The WHERE clause skips rows that match what is stored, so
        # rowcount = new rows + rows that really changed.
        cur.execute(sql.SQL("""
            INSERT INTO {target} ({cols})
            SELECT {cols} FROM {stage}
            ON CONFLICT (ticker, trade_date) DO UPDATE
               SET {assignments}, {touched} = now()
             WHERE {changed}
        """).format(
            target=target,
            cols=col_list,
            stage=stage,
            assignments=sql.SQL(", ").join(
                sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in value_cols
            ),
            touched=sql.Identifier(touched_col),
            changed=sql.SQL(" OR ").join(_changed(target, c) for c in value_cols),
        ))
        written = cur.rowcount

    inserted = len(df) - existing
    updated = written - inserted
    return UpsertResult(inserted=inserted, updated=updated, unchanged=existing - updated)


def upsert_prices(conn: psycopg.Connection, df: pd.DataFrame) -> UpsertResult:
    return _upsert(conn, "prices", df, PRICE_VALUES, touched_col="updated_at")


def upsert_features(conn: psycopg.Connection, df: pd.DataFrame) -> UpsertResult:
    return _upsert(conn, "features", df, FEATURE_VALUES, touched_col="computed_at")


def load_prices(conn: psycopg.Connection, ticker: str) -> pd.DataFrame:
    """Full stored history for one ticker, oldest first."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ticker, trade_date, adj_close FROM prices "
            "WHERE ticker = %s ORDER BY trade_date",
            (ticker,),
        )
        rows = cur.fetchall()
    conn.commit()
    return pd.DataFrame(rows, columns=["ticker", "trade_date", "adj_close"])
