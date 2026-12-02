# Ingestion

Source-specific Python jobs download Everef archives, retain compressed
originals, and publish typed Parquet. Airflow owns canonical S3 writes.
`--local` selects a filesystem data root with the same logical layout.

| Job | Trigger and scope |
|---|---|
| Market history | Unbounded daily check of all listed dates since June 1, 2022 against accepted counts (`accepted-counts.json`), plus bounded date-range backfills. Skips unchanged and unlisted dates without downloads, accepts valid partial growth at actual validated counts, and fails with an error on any smaller replacement attempt. |
| References | Resolves the newest dated archive from Everef's `/reference-data/history/` index (byte-identical to `reference-data-latest.tar.xz`), retains the compressed original at `originals/everef/reference-data/{YYYY-MM-DD}.tar.xz`, indexes metadata in `state/everef/reference-data/archives.json`, and publishes typed Parquet: 6 current dimensions + same-extract manufacturing & publication status behind atomic `typed/everef/reference-data/latest.json`, plus Hive-partitioned content-addressed history indexed by `typed/everef/reference-data/extracts.parquet`. Historical mode (`--history`) backfills all available dated extracts from April 29, 2023 onward (including partial early extracts) without rolling back `latest.json`. Offline replay mode (`--replay-originals`) makes zero HTTP calls and projects typed Parquet directly from already-retained originals listed in `archives.json`. |
| Everef and Fuzzwork order snapshots | Manual CLI-only (`eve-ingest everef market-orders`, `eve-ingest everef fuzzwork-orders`; not exposed in Airflow). Retains compressed originals and publishes Hive-partitioned `source_date={YYYY-MM-DD}` typed `zstd` Parquet keyed by snapshot identity; replay is idempotent and converges from retained originals. |

The first S3 or local backfill can reuse compressed Everef market files already
placed under `originals/everef/market-history/{YYYY-MM-DD}.csv.bz2`. Presence of
an original alone never marks a date accepted: ingestion validates it under the
same rules and compares its validated row count (`local_rows`) against Everef's
`totals.json`. Matching archives are reused without downloading; archives with
`local_rows > totals[date]` log a clear warning and are reused without
shrinking; archives with `local_rows < totals[date]` trigger a redownload from
Everef (still refusing any shrink below `local_rows`); and corrupt or invalid
originals fail validation. Existing database rows are not needed for seeding. A
fresh local run can download directly from Everef instead.

The [data lifecycle](../docs/data_lifecycle.md) specifies each validation and
replacement rule. The [storage layout](../docs/storage_layout.md) distinguishes
retained originals, accepted inputs, state indexes, and staged outputs. Fetch
details belong in Airflow logs. See the [Compose runbook](../infra/local/README.md)
for end-to-end verification.
