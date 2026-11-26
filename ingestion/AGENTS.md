# ingestion/AGENTS.md

Read this for source clients, extraction, validation, file publication, or
ingestion tests. Read `../docs/data_lifecycle.md` for publication order and retry
rules, `../docs/storage_layout.md` for durable state, and
`../docs/data_dictionary.md` for fields and grain.

## Source Contracts

- **Everef market history:** Daily CSV archives at `data.everef.net/market-history/`.
  Existing `(date, region_id, type_id)` rows are immutable; republishes only add
  previously missing keys. See the [saved-archive comparison](../experiments/everef/market_history_revisions/analysis.ipynb).
  Select all missing or growing dates using `totals.json` and the accepted
  counts. Check that every row matches the filename date and that
  `(region_id, type_id)` is non-null and unique within that file.
- **Everef references:** Make a full daily download. Retain distinct originals
  and the extract identity. Backfill only available unified extracts since
  2023-04-29. Publish manufacturing activity, materials, products, and
  type/group publication status from the same extract. Keep fetch times in
  Airflow logs.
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
  reference extract identity; use job logs for operational details.
- Test duplicate keys, mismatched dates, partial growth, and retries at the
  publication interface. Verify both manual order sources with fixtures.
- Update dataset contracts when source semantics change.
