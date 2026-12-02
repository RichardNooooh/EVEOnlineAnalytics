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
- Order-snapshot ingestion (`eve-ingest everef market-orders` and
  `eve-ingest everef fuzzwork-orders`) is a manual CLI-only capability and is
  not exposed in Airflow.

## One-Week Cutover Check

1. Build the local ingestion and transformation images (`mise run ingestion:image`
   and `mise run transformation:image`) and start the Compose stack
   (`mise run airflow:up`) with an **empty local data directory** and
   `EVE_MARKET_STORAGE_MODE=local`.
2. Trigger `backfill_market_history` for a one-week window (or run
   `eve-ingest everef market-history --start-date <YYYY-MM-DD> --end-date <YYYY-MM-DD> --local --data-root .local/data`).
   Verify it writes compressed originals
   (`originals/everef/market-history/{YYYY-MM-DD}.csv.bz2`), typed Parquet
   (`typed/everef/market-history/{YYYY-MM-DD}.parquet`), and
   `state/everef/market-history/accepted-counts.json` for the available dates
   without requiring manually uploaded archives.
3. Trigger `publish_market_marts` (or run `mise run transform:build`, which
   wraps `uv --directory transformation run eve-transform publish-marts --local --data-root .local/data`)
   over that local data. Both marts and their dependency tests must pass before
   the job updates `curated/market-marts/latest.json`.
4. Open the two Parquet outputs referenced by `curated/market-marts/latest.json`
   with standalone DuckDB (`mise run duckdb:connect`, without an Airflow
   connection). Verify the expected date coverage and that the
   `(market_date, region_id, type_id)` key sets match in both directions:
   ```sql
   SELECT MIN(market_date), MAX(market_date), COUNT(DISTINCT market_date), COUNT(*)
   FROM curated_daily_prices;

   SELECT COUNT(*) AS prices_not_in_volume FROM (
     SELECT market_date, region_id, type_id FROM curated_daily_prices
     EXCEPT
     SELECT market_date, region_id, type_id FROM curated_trade_volume
   );

   SELECT COUNT(*) AS volume_not_in_prices FROM (
     SELECT market_date, region_id, type_id FROM curated_trade_volume
     EXCEPT
     SELECT market_date, region_id, type_id FROM curated_daily_prices
   );
   ```
5. For scheduled daily refreshes, enable `daily_market_refresh` (default
   `0 14 * * *` UTC via `EVE_MARKET_DAILY_SCHEDULE`), which runs
   `refresh_market_history` (`pool_slots=1`) and `sync_current_references`
   (`pool_slots=1`) before `publish_market_marts` (`pool_slots=2`).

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
- **Current reference archive sync:** Run `daily_market_refresh`,
  `bootstrap_backfill_all`, or the CLI directly
  (`eve-ingest everef references --local --data-root .local/data`) to resolve the
  newest dated archive in Everef's `/reference-data/history/` index, publish all
  6 current dimensions (`types`, `regions`, `groups`, `categories`,
  `market_groups`, `meta_groups`) and same-extract manufacturing & publication
  status behind `typed/everef/reference-data/latest.json`, and skip re-download
  when that archive date, `etag`, and typed outputs are already present.
- **Full reference archive history (from `2023-04-29`):** Trigger
  `backfill_references` with `start_date=2023-04-29` and blank `end_date` (or
  run `eve-ingest everef references --history --start-date 2023-04-29 --local --data-root .local/data`).
  This retains all available dated archives—including pre-`2023-10-02` partial
  extracts—at `originals/everef/reference-data/{YYYY-MM-DD}.tar.xz`, indexes
  them in `state/everef/reference-data/archives.json` and
  `typed/everef/reference-data/extracts.parquet`, and publishes deduplicated
  Hive-partitioned manufacturing and publication-status Parquet without rolling
  back `latest.json`.
- **Offline replay of retained originals (`--replay-originals`):** When
  compressed `.tar.xz` originals are already retained in S3 or `--local` storage
  (indexed in `state/everef/reference-data/archives.json`), run:
  ```bash
  eve-ingest everef references --replay-originals --local --data-root .local/data
  ```
  (optionally bounded with `--start-date` / `--end-date`). Unlike normal
  auto-convergence, `--replay-originals` makes **zero HTTP requests** to Everef.
  Use it to rebuild typed Parquet completely offline after schema/projection
  changes or to project already-downloaded local archives without pulling newer
  upstream dates.
- **Standalone DuckDB inspection of published references:**
  - Read current dimensions from `typed/everef/reference-data/latest.json`
    (`dimensions.types`, `dimensions.meta_groups`, etc.).
  - Query historical recipes or publication reversals across dates in pure SQL
    using `extracts.parquet` and Hive-partitioned history directories:
    ```sql
    SELECT e.archive_date, m.blueprint_type_id, m.material_type_id, m.quantity
    FROM read_parquet('.local/data/typed/everef/reference-data/extracts.parquet') e
    JOIN read_parquet(
        '.local/data/typed/everef/reference-data/history/manufacturing/manufacturing_hash=*/materials.parquet',
        hive_partitioning = true
    ) m USING (manufacturing_hash)
    WHERE e.archive_date IN (DATE '2024-09-18', DATE '2024-09-19')
      AND m.blueprint_type_id = 687
    ORDER BY e.archive_date, m.material_type_id;
    ```
- **Parallel backfills:** Because `backfill_market_history` and
  `backfill_references` each take `pool_slots=1` in the 2-slot
  `canonical_market_writer` pool, they can run concurrently while still
  serializing against `pool_slots=2` mart builds.
- **Order snapshots (CLI-only):** Run `eve-ingest everef market-orders` or
  `eve-ingest everef fuzzwork-orders` directly via CLI when needed; neither is
  exposed in Airflow or part of the daily refresh or `canonical_market_writer`.

See the [ingestion guide](../../ingestion/README.md) and
[transformation guide](../../transformation/README.md) for the job contracts.
