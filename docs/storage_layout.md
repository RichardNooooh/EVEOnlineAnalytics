# Storage Layout

Private S3 is the default durable root. `--local` substitutes a filesystem root
with the same logical layout. It is neither a cache of S3 nor a fallback on
S3 failure.

## Durable Data

| Area | Retained files | Identity and replacement |
|---|---|---|
| Compressed originals | Everef market archives (`originals/everef/market-history/{YYYY-MM-DD}.csv.bz2`), dated reference extracts (`originals/everef/reference-data/{YYYY-MM-DD}.tar.xz`), and manually ingested order snapshots (`originals/everef/market-orders/{YYYY-MM-DD}/market-orders-{snapshot_time}.v3.csv.bz2`, `originals/everef/fuzzwork-orders/{YYYY-MM-DD}/fuzzwork-orderset-{order_set_id}-{snapshot_time}.csv.gz`) | One current market original per market date; one dated reference original per archive date (SHA-256 recorded in `archives.json`); one order original per snapshot within its source |
| Typed market inputs | One Parquet file per market date (`typed/everef/market-history/{YYYY-MM-DD}.parquet`), across all regions | Replace the whole validated date, not individual rows |
| Typed reference inputs | Atomic manifest (`typed/everef/reference-data/latest.json`), extract catalog (`typed/everef/reference-data/extracts.parquet`), latest 6 dimensions (`dimensions/{extract_hash}/{types,regions,groups,categories,market_groups,meta_groups}.parquet`), and Hive-partitioned content-addressed history (`history/manufacturing/manufacturing_hash={hash}/{activities,materials,products}.parquet`, `history/type_publication_status/type_publication_hash={hash}/data.parquet`, `history/group_publication_status/group_publication_hash={hash}/data.parquet`) | Current dimensions are immutable per `extract_hash` and published atomically through `latest.json`; historical tables deduplicate identical canonical core states and are joined through `extracts.parquet` one extract at a time |
| Typed order inputs | Hive-partitioned `zstd` Parquet for each manually ingested snapshot (`typed/everef/market-orders/source_date={YYYY-MM-DD}/market-orders-{snapshot_time}.parquet` and `typed/everef/fuzzwork-orders/source_date={YYYY-MM-DD}/fuzzwork-orderset-{order_set_id}-{snapshot_time}.parquet`) | Manual CLI-only capability (not in Airflow); separate Everef and Fuzzwork datasets; replay does not append duplicates |
| Market refresh state | JSON map from market date to accepted row count (`state/everef/market-history/accepted-counts.json`) | Replace after successful file publication; not an acquisition ledger |
| Reference archive index | JSON map from archive date to content hash, ETag, size, source build time / time basis, and members (`state/everef/reference-data/archives.json`) | Update only after the verified `.tar.xz` original is durably stored; enables ETag skip checks and resumable backfills without a daily fetch ledger |
| Curated outputs | Compact `zstd` Parquet for both market marts (`curated/market-marts/builds/{build_id}/curated_{daily_prices,trade_volume}.parquet`) | Publish both atomically through `curated/market-marts/latest.json`; prune unreferenced builds older than the configured grace window (default 24h) |

Paths or extract metadata can carry the reference content hash. Do not repeat
download URLs, hashes, or fetch timestamps on each analytical row.

## Publication Boundaries

- S3 publishes one complete object at a time. In filesystem mode, publish a
  replacement file by staging on the same filesystem and renaming after
  validation. Neither mode promises one commit across a market backfill.
- Mart output paths for a candidate build are separate from the files named by
  `latest`. The manifest points to both validated mart locations. A reader
  resolves it once instead of globbing output directories. Superseded outputs
  may expire once readers that resolved the earlier manifest can finish; there
  is no permanent export history.
- One Airflow deployment controls canonical writes. See the
  [lifecycle](data_lifecycle.md) for the ordering of writes and failure behavior.

## Scratch

Containers use temporary local space to stage downloads, Parquet candidates, and
DuckDB work files. A full dbt run reads required typed inputs once into scratch
rather than downloading the originals or repeatedly scanning S3. Scratch is
not a durable cache, and nobody reads its contents as a publication.
