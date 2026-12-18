-- Example queries. Run all of them with:
--   docker compose exec -T db psql -U quantstream < sql/example_queries.sql

-- 1. Latest signals per ticker: price, RSI, and where the price sits in its
--    Bollinger band (0 = lower band, 1 = upper band).
SELECT DISTINCT ON (ticker)
       ticker, trade_date, round(adj_close::numeric, 2) AS adj_close,
       round(rsi_14::numeric, 1) AS rsi_14,
       round(((adj_close - bb_lower) / nullif(bb_upper - bb_lower, 0))::numeric, 2) AS band_position,
       round(volatility_20d::numeric, 3) AS vol_20d
FROM features
ORDER BY ticker, trade_date DESC;

-- 2. Monthly OHLC bars per ticker with TimescaleDB's time_bucket, first and last.
--    first()/last() pick the value at the earliest/latest trade_date in each bucket.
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

-- 3. Overbought and oversold days in the last 90 days (classic 70 / 30 RSI thresholds).
SELECT ticker,
       count(*) FILTER (WHERE rsi_14 > 70) AS overbought_days,
       count(*) FILTER (WHERE rsi_14 < 30) AS oversold_days
FROM features
WHERE trade_date >= (SELECT max(trade_date) FROM features) - INTERVAL '90 days'
GROUP BY ticker
ORDER BY ticker;

-- 4. Days that closed outside the Bollinger bands this year, most recent first.
SELECT ticker, trade_date,
       round(adj_close::numeric, 2) AS adj_close,
       CASE WHEN adj_close > bb_upper THEN 'above upper' ELSE 'below lower' END AS breakout
FROM features
WHERE trade_date >= date_trunc('year', (SELECT max(trade_date) FROM features))
  AND (adj_close > bb_upper OR adj_close < bb_lower)
ORDER BY trade_date DESC
LIMIT 10;

-- 5. Annual return and realized volatility per ticker and year. Volatility here
--    is the full-year standard deviation of daily returns, annualized.
SELECT ticker,
       extract(year FROM trade_date)::int                             AS year,
       round((100 * (exp(sum(ln(1 + daily_return))) - 1))::numeric, 1) AS return_pct,
       round((100 * stddev_samp(daily_return) * sqrt(252))::numeric, 1) AS volatility_pct
FROM features
WHERE daily_return IS NOT NULL AND trade_date >= '2024-01-01'
GROUP BY ticker, year
ORDER BY ticker, year;

-- 6. Correlation of daily returns with SPY (the S&P 500 ETF) over the last year.
SELECT f.ticker,
       round(corr(f.daily_return, spy.daily_return)::numeric, 2) AS corr_with_spy
FROM features f
JOIN features spy ON spy.ticker = 'SPY' AND spy.trade_date = f.trade_date
WHERE f.ticker <> 'SPY'
  AND f.trade_date >= (SELECT max(trade_date) FROM features) - INTERVAL '1 year'
GROUP BY f.ticker
ORDER BY corr_with_spy DESC;

-- 7. Data freshness: last loaded day and last write per ticker. Useful for monitoring.
SELECT ticker, max(trade_date) AS last_trade_date, max(updated_at) AS last_write
FROM prices
GROUP BY ticker
ORDER BY ticker;

-- 8. Hypertable chunks behind the prices table (one per year).
SELECT chunk_name, range_start::date, range_end::date
FROM timescaledb_information.chunks
WHERE hypertable_name = 'prices'
ORDER BY range_start;
