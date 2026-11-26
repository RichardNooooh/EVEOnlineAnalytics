# Local Compose Runbook

This runbook defines how to verify the
[Parquet cutover](../../docs/adr/adr-013-s3-first-parquet-publication.md).
The acceptance sequence below is for the Parquet jobs; those job entry points
are not yet implemented.

## What Runs Locally

Compose starts Airflow and its PostgreSQL metadata database. Airflow starts the
ingestion and dbt job containers. Each container gets job-local scratch.
`--local` selects a filesystem data root rather than S3, so this workflow uses
no AWS credentials. Use a disposable local data directory for verification.

## One-Month Cutover Check

1. Start the Compose stack with an **empty local data directory**.
2. Run a one-month Everef market-history backfill in `--local` mode. Check that
   it writes the compressed originals, typed Parquet, and accepted row counts
   for the available dates. It must not require manually uploaded archives.
3. Run the mart build over that local data. Both marts and their dependency
   tests must pass before the job publishes `latest`.
4. Open the two Parquet outputs referenced by `latest` with standalone
   DuckDB, without an Airflow connection. Verify the expected date coverage
   and the same market keys in both marts.

## Full Historical Load

Use the same ingestion path to backfill market history from **2022-06-01**
and available Everef reference extracts from **2023-04-29**. A full market and
reference load is supported scope, not a requirement for the one-month
acceptance check. Run Everef and Fuzzwork order ingestion separately on request;
neither is part of the daily refresh or the historical market/reference load.

See the [ingestion guide](../../ingestion/README.md) and
[transformation guide](../../transformation/README.md) for the job contracts.
