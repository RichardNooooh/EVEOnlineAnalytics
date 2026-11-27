# ingestion/AGENTS.md

Read this for source clients, extraction, validation, file publication, or
ingestion tests. Read `../docs/data_lifecycle.md` for publication order and retry
rules, `../docs/storage_layout.md` for durable state, and
`../docs/data_dictionary.md` for fields and grain.

## Source Contracts

- **Everef market history:** Daily CSV archives at `data.everef.net/market-history/`.
  Existing `(date, region_id, type_id)` rows are immutable; republishes only add
  previously missing keys. See the [saved-archive comparison](../experiments/everef/market_history_revisions/analysis.ipynb).
  Support both unbounded daily refresh (all listed dates in `totals.json` from
  `2022-06-01` onward) and bounded date-range backfills, skipping unchanged and
  unlisted dates with zero archive downloads. Check that every row matches the
  filename date and that `(region_id, type_id)` is non-null and unique within
  that file. For unaccepted dates with an existing/seeded compressed original,
  validate it under the same rules and compare `local_rows` against
  `totals[date]` (reuse on equality, emit a warning and reuse without shrinking
  when `local_rows > totals[date]`, redownload when `local_rows < totals[date]`).
  Accept valid partial growth at the actual validated row count; emit an error
  and fail on any smaller replacement attempt without overwriting existing files
  or `accepted-counts.json`.
- **Everef references:** Resolve the newest dated archive from
  `/reference-data/history/` (empirically byte-identical to
  `reference-data-latest.tar.xz`), skipping re-download when that archive date
  and `etag` are already retained. Backfill all available dated extracts from
  `2023-04-29` onward, retaining pre-`2023-06-18` partial extracts rather than
  skipping them. Store compressed originals by archive date under
  `originals/everef/reference-data/{YYYY-MM-DD}.tar.xz` and index archive
  metadata (`extract_hash`, `etag`, `size`, `source_build_time` vs
  `archive_date` `time_basis`, members) in
  `state/everef/reference-data/archives.json` only after durable storage. Keep
  fetch events in Airflow logs. Typed reference Parquet projections follow
  historical archive exploration.
- **Order snapshots:** Everef market orders and Fuzzwork order sets are
  separate manual jobs. Preserve observations by snapshot; replay must not
  duplicate the same snapshot's rows.
- **ESI:** Not implemented. Market history `average` means VWAP. If adding ESI
  ingestion, respect `Expires`, the global request limit, and error backoff.

## Publication Rules

- Default to private S3; use the same layout in explicit `--local` mode. Keep
  originals separate from typed input Parquet. Process candidates on temporary
  scratch and validate before publishing.
- Route canonical S3 writes through Airflow. Keep the accepted counts and
  reference archive index; use job logs for operational details.
- Test duplicate keys, mismatched dates, partial growth, shrink rejection,
  seeded-original inspection, and retries at the publication interface. Verify
  both manual order sources with fixtures.
- Update dataset contracts when source semantics change.
