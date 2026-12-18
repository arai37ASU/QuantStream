-- QuantStream schema. Safe to run on every pipeline start: every statement is
-- idempotent, so the pipeline applies it itself instead of relying on a
-- separate migration step.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Raw daily bars as they came from the source, after validation.
CREATE TABLE IF NOT EXISTS prices (
    ticker      TEXT             NOT NULL,
    trade_date  DATE             NOT NULL,
    open        DOUBLE PRECISION,
    high        DOUBLE PRECISION,
    low         DOUBLE PRECISION,
    close       DOUBLE PRECISION NOT NULL,
    adj_close   DOUBLE PRECISION NOT NULL,
    volume      BIGINT,
    source      TEXT             NOT NULL DEFAULT 'yfinance',
    ingested_at TIMESTAMPTZ      NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ      NOT NULL DEFAULT now(),
    -- The upsert target. TimescaleDB requires unique keys on a hypertable to
    -- include the time column, which this one does.
    PRIMARY KEY (ticker, trade_date),
    CHECK (close > 0 AND adj_close > 0),
    CHECK (volume IS NULL OR volume >= 0)
);

-- Chunks of about a year: roughly 252 rows per ticker per chunk, so few chunks
-- even with decades of history. TimescaleDB treats '1 year' as a fixed length,
-- so chunk boundaries don't fall on 1 January.
SELECT create_hypertable('prices', 'trade_date',
                         chunk_time_interval => INTERVAL '1 year',
                         if_not_exists => TRUE);

-- Features derived from prices.adj_close, one row per price row. Warm-up rows
-- (for example the first 19 days of a 20-day window) are stored with NULLs.
CREATE TABLE IF NOT EXISTS features (
    ticker          TEXT             NOT NULL,
    trade_date      DATE             NOT NULL,
    adj_close       DOUBLE PRECISION NOT NULL,
    daily_return    DOUBLE PRECISION,
    volatility_20d  DOUBLE PRECISION,
    rsi_14          DOUBLE PRECISION,
    bb_middle       DOUBLE PRECISION,
    bb_upper        DOUBLE PRECISION,
    bb_lower        DOUBLE PRECISION,
    computed_at     TIMESTAMPTZ      NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date)
);

SELECT create_hypertable('features', 'trade_date',
                         chunk_time_interval => INTERVAL '1 year',
                         if_not_exists => TRUE);
