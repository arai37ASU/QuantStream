-- Runs once, the first time the database volume is created (Postgres image
-- convention for /docker-entrypoint-initdb.d). The upsert tests use this
-- separate database so they never touch real pipeline data.
CREATE DATABASE quantstream_test;
