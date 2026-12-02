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
  (skipping unchanged `date`/`etag` when typed Parquet is already published) and
  backfill all available dated extracts from `2023-04-29` onward, retaining
  pre-`2023-10-02` partial extracts. Publish 6 current dimensions (`types`,
  `regions`, `groups`, `categories`, `market_groups`, `meta_groups`) and
  same-extract manufacturing/publication tables atomically behind
  `typed/everef/reference-data/latest.json`, and deduplicated Hive-partitioned
  historical tables indexed by `typed/everef/reference-data/extracts.parquet`.
  Reject empty core members for `latest`, filter null-`type_id` Hoboleaks stubs
  with warnings, enforce monotonic `latest.json`, and support offline
  `--replay-originals` over retained `originals/`. See
  `../docs/data_lifecycle.md#reference-extracts`.
- **Order snapshots:** Everef market orders (`.v3.csv.bz2`) and Fuzzwork order
  sets (`.csv.gz` headerless TSV) are separate manual CLI-only capabilities
  (`eve-ingest everef market-orders`, `eve-ingest everef fuzzwork-orders`) and
  are not exposed in Airflow. Retain originals and publish Hive-partitioned
  `source_date={YYYY-MM-DD}` typed `zstd` Parquet keyed by snapshot identity;
  replay is idempotent and missing typed files converge from retained originals.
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
