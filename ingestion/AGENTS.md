# ingestion/AGENTS.md

Read this for source clients, extraction, validation, file publication, or
ingestion tests. Read `../docs/data_lifecycle.md` for publication order and retry
rules, `../docs/storage_layout.md` for durable state, and
`../docs/data_dictionary.md` for fields and grain.

## Source Contracts

- **Everef market history:** Daily CSV archives at `data.everef.net/market-history/`.
  Existing `(date, region_id, type_id)` rows are immutable; republishes only add
  previously missing keys (see [saved-archive comparison](../experiments/everef/market_history_revisions/analysis.ipynb)).
  Refresh via `totals.json` from `2022-06-01` onward, validate filename-date match
  and non-null unique `(region_id, type_id)`, accept partial growth, and reject any
  smaller replacement. See `../docs/data_lifecycle.md#market-history` for seeded-original
  and retry rules.
- **Everef references:** Sync the newest dated archive from `/reference-data/history/`
  (skipping unchanged `date`/`etag`) and backfill all available dated extracts from
  `2023-04-29` onward, retaining pre-`2023-06-18` partial extracts. Index retained
  archives in `state/everef/reference-data/archives.json` only after durable storage;
  keep fetch events in Airflow logs. See `../docs/data_lifecycle.md#reference-extracts`.
- **Order snapshots:** Everef market orders and Fuzzwork order sets are separate
  manual jobs. Preserve observations by snapshot; replay must not duplicate rows.
- **ESI:** Not implemented. Market history `average` means VWAP. If adding ESI
  ingestion, respect `Expires`, the global request limit, and error backoff.

## Publication Rules

- Default to private S3; use the same layout in explicit `--local` mode. Keep
  originals separate from typed input Parquet. Stage and validate candidates on
  temporary scratch before publishing.
- Route canonical S3 writes through Airflow. Keep `accepted-counts.json` and
  `archives.json`; use job logs for operational details.
- Test duplicate keys, mismatched dates, partial growth, shrink rejection,
  seeded-original inspection, and retries at the publication interface. Verify
  both manual order sources with fixtures.
- Update dataset contracts when source semantics change.
