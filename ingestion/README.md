# Ingestion

Source-specific Python jobs download Everef archives, retain compressed
originals, and publish typed Parquet. Airflow owns canonical S3 writes.
`--local` selects a filesystem data root with the same logical layout.

| Job | Trigger and scope |
|---|---|
| Market history | Unbounded daily check of all listed dates since June 1, 2022 against accepted counts (`accepted-counts.json`), plus bounded date-range backfills. Skips unchanged and unlisted dates without downloads, accepts valid partial growth at actual validated counts, and fails with an error on any smaller replacement attempt. |
| References | Resolves the newest dated archive from Everef's `/reference-data/history/` index (byte-identical to `reference-data-latest.tar.xz`) and skips re-download when that archive date and `etag` are already retained. Historical mode (`--history`) backfills all available dated extracts beginning April 29, 2023—including pre-June 18, 2023 partial extracts—storing each dated archive at `originals/everef/reference-data/{YYYY-MM-DD}.tar.xz` and indexing metadata (including SHA-256 `extract_hash`) in `state/everef/reference-data/archives.json`. Typed reference Parquet projections follow archive exploration. |
| Everef and Fuzzwork order snapshots | Manual only. Preserve distinct snapshots and make replay of the same snapshot idempotent. |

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
