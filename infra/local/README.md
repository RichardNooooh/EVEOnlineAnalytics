# Local Compose Runbook

This runbook defines how to verify the
[Parquet cutover](../../docs/adr/adr-013-s3-first-parquet-publication.md) using
the local Airflow Compose stack and `eve-ingest` jobs.

## What Runs Locally

Compose starts Airflow and its PostgreSQL metadata database (`mise run airflow:up`).
Airflow starts the ingestion and dbt job containers, each with job-local scratch.
`--local` selects a filesystem data root rather than S3, so local verification
requires no AWS credentials. Use a disposable local data directory for cutover
checks.

During startup, `airflow-init` idempotently provisions a 2-slot writer pool
(`EVE_MARKET_WRITER_POOL`, defaulting to `canonical_market_writer`, `slots=2`):

- Market-history and reference ingestion tasks each acquire **`pool_slots=1`**,
  so market and reference backfills can run in parallel across disjoint storage
  prefixes (`1 + 1 <= 2`).
- Curated mart builds acquire **`pool_slots=2`**, making any market or reference
  ingestion mutually exclusive with a mart build (`1 + 2 > 2`).
- Manual order-snapshot DAGs (`backfill_market_orders`,
  `backfill_fuzzwork_orders`) run outside `canonical_market_writer`.

## One-Week Cutover Check

1. Build the local ingestion image (`mise run ingestion:image`) and start the
   Compose stack (`mise run airflow:up`) with an **empty local data directory**
   and `EVE_MARKET_STORAGE_MODE=local`.
2. Trigger `backfill_market_history` for a one-week window (or run
   `eve-ingest everef market-history --start-date <YYYY-MM-DD> --end-date <YYYY-MM-DD> --local --data-root .local/data`).
   Verify it writes compressed originals
   (`originals/everef/market-history/{YYYY-MM-DD}.csv.bz2`), typed Parquet
   (`typed/everef/market-history/{YYYY-MM-DD}.parquet`), and
   `state/everef/market-history/accepted-counts.json` for the available dates
   without requiring manually uploaded archives.
3. Run the Parquet mart build over that local data. Both marts and their
   dependency tests must pass before the job publishes `latest`.
4. Open the two Parquet outputs referenced by `latest` with standalone DuckDB,
   without an Airflow connection. Verify the expected date coverage and the same
   market keys in both marts.

## Full Historical Load

A full historical market and reference load is separate from the one-week
cutover check and uses the same storage layout and `canonical_market_writer`
concurrency rules:

- **Market history backfill (from `2022-06-01`):** Trigger
  `backfill_market_history` with `start_date=2022-06-01` and the target
  `end_date`, or run the CLI directly:
  ```bash
  eve-ingest everef market-history --start-date 2022-06-01 --end-date <YYYY-MM-DD> --local --data-root .local/data
  ```
- **Unbounded daily market-history refresh (CLI):** Omit `--start-date` and
  `--end-date` to check every listed date in Everef's `totals.json` from
  `2022-06-01` onward, skipping unchanged dates with zero downloads:
  ```bash
  eve-ingest everef market-history --local --data-root .local/data
  ```
- **Current reference archive sync:** Trigger `sync_references` (or run
  `eve-ingest everef references --local --data-root .local/data`) to resolve the
  newest dated archive in Everef's `/reference-data/history/` index, skipping
  re-download when that date and `etag` are already retained.
- **Full reference archive history (from `2023-04-29`):** Trigger
  `backfill_references` with `start_date=2023-04-29` and blank `end_date` (or
  run `eve-ingest everef references --history --start-date 2023-04-29 --local --data-root .local/data`).
  This retains all available dated archives—including pre-`2023-06-18` partial
  extracts—at `originals/everef/reference-data/{YYYY-MM-DD}.tar.xz` and indexes
  metadata (including SHA-256 `extract_hash`) in
  `state/everef/reference-data/archives.json`.
- **Parallel backfills:** Because `backfill_market_history` and
  `backfill_references` each take `pool_slots=1` in the 2-slot
  `canonical_market_writer` pool, they can run concurrently while still
  serializing against `pool_slots=2` mart builds.
- **Order snapshots:** Trigger `backfill_market_orders` and
  `backfill_fuzzwork_orders` separately on request; neither is part of the daily
  refresh, the historical market/reference load, or `canonical_market_writer`.

See the [ingestion guide](../../ingestion/README.md) and
[transformation guide](../../transformation/README.md) for the job contracts.
