# Data Lifecycle

## Market History

1. Compare Everef's [`totals.json`](https://data.everef.net/market-history/totals.json)
   with the accepted row-count index (`state/everef/market-history/accepted-counts.json`).
   The unbounded daily refresh checks every listed date from **2022-06-01**
   onward and selects dates with no accepted file or an increased source count;
   bounded backfills check `[start_date, end_date]` inclusive. Unlisted dates
   and unchanged counts skip with zero archive downloads. If upstream advertises
   fewer rows than already accepted, log a warning and skip without downloading.
   The observed delay before dates stop growing is not a cutoff.
2. For each selected date, obtain the compressed original and parse it into typed
   Parquet. Every row must match the filename date. Within that file,
   `(region_id, type_id)` must be non-null and unique.
   - If an unaccepted date already has a compressed original in storage
     (`originals/everef/market-history/{YYYY-MM-DD}.csv.bz2`), validate that
     existing/seeded original under the exact same rules (corrupt or invalid
     archives fail validation; presence alone never marks a date accepted) and
     compare its validated row count (`local_rows`) against `totals[date]`:
     - `local_rows == totals[date]`: reuse the local original without an HTTP
       download.
     - `local_rows > totals[date]`: emit a clear warning that the validated
       local archive exceeds `totals.json`, and still reuse it without shrinking.
     - `local_rows < totals[date]`: redownload from Everef and validate,
       refusing any replacement with fewer rows than `local_rows`.
3. Keep one accepted original and one typed Parquet file for the date. A valid
   update that strictly adds rows is accepted even if it falls short of the
   advertised count; log the mismatch and record the actual validated row count
   so the next refresh rechecks the date. Any attempt to replace an accepted or
   already-published file with a smaller archive emits an error and fails the
   date without overwriting existing originals, typed Parquet, or
   `accepted-counts.json`.
4. Advance the index only after the files are published, using the actual
   validated row count. If a run stops after writing files but before updating
   the index, retries inspect the existing published Parquet row count as a
   floor and converge cleanly without skipping or shrinking.

Everef adds previously missing `(date, region_id, type_id)` keys rather than
changing or removing existing rows. The count comparison relies on that source
contract; it would not detect same-count edits. See the
[archive comparison](../experiments/everef/market_history_revisions/README.md).

## Reference Extracts

- Resolve the newest dated archive from Everef's `/reference-data/history/`
  JSON index (empirically byte-identical in `etag`, `size`, and `last_modified`
  to `reference-data-latest.tar.xz`). Skip re-downloading when that archive date
  and `etag` are already retained in `state/everef/reference-data/archives.json`
  and the dated `.tar.xz` exists. Log fetch events and hashes in Airflow logs
  rather than maintaining a durable fetch ledger.
- Backfill available dated unified reference extracts from **2023-04-29**
  onward, retaining pre-**2023-06-18** partial extracts (which lack
  `blueprints.json`, and before `2023-05-29` also lack `groups.json`, with
  `2023-04-29` also lacking `meta.json`; `regions.json` is absent until late
  October 2023 — see [early 2023 archive member coverage](data_dictionary.md#early-2023-archive-member-coverage))
  rather than skipping them so historical schema and recipe evolution can be
  inspected. A date missing from the upstream index is not a locally missing
  daily observation; leave upstream gaps unfilled and do not ingest older CCP
  SDEs as part of this history.
- Verify each archive in job-local scratch before writing. Retain one compressed
  original per dated archive
  (`originals/everef/reference-data/{YYYY-MM-DD}.tar.xz`) — because `meta.json`
  embeds a per-build timestamp, outer `.tar.xz` hashes are unique per build even
  when member data is unchanged — and update
  `state/everef/reference-data/archives.json` (which records each archive's
  SHA-256 `extract_hash`) only after the original is durably stored.
- Project each archive to typed Parquet in job-local scratch with strict
  validation:
  - Filter and log unreleased Hoboleaks null-`type_id` stub entries in
    `types.json` (`{"type_materials": ...}`) rather than failing on upstream
    pre-release stubs; fail on malformed non-stub records, duplicate primary
    IDs, missing/non-boolean `published` flags, or non-positive manufacturing
    quantities.
  - Require all seven tracked members (`types`, `regions`, `groups`,
    `categories`, `market_groups`, `meta_groups`, `blueprints`) to be present
    **and non-empty** (`is_complete = true`) before an extract can promote
    `latest.json`. This prevents empty upstream glitches (such as Everef's
    `2024-06-12` empty `meta_groups.json`) or pre-`2023-10-02` partial builds
    from displacing current dimensions. Daily sync (`everef references`) fails
    without changing `latest.json` if the newest archive is incomplete;
    historical backfill (`--history`) and offline replay (`--replay-originals`)
    still publish valid historical tables for partial extracts.
  - Deduplicate historical manufacturing (`activities`, `materials`, `products`)
    and type/group publication-status snapshots by canonical core SHA-256 hash
    under Hive-partitioned `history/` directories, update
    `typed/everef/reference-data/extracts.parquet`, and write
    `typed/everef/reference-data/latest.json` **last** only after all 6 current
    dimension files and 5 same-extract historical files succeed.
  - Guard `latest.json` monotonically by `(archive_date, source_build_time)`:
    backfilling an older complete extract after a newer one populates
    `history/` and `extracts.parquet` without writing superseded `dimensions/`
    files or rolling back `latest.json`.
- **Auto-convergence vs. offline `--replay-originals`:** During normal
  `everef references` / `--history` runs, an archive whose `archive_date`,
  `etag`, and retained original already exist skips the `.tar.xz` HTTP download
  and automatically projects missing typed Parquet from `originals/`. Passing
  `--replay-originals` performs **zero HTTP requests** to Everef, reading
  `state/everef/reference-data/archives.json` (with optional `--start-date` /
  `--end-date`) and projecting directly from retained `originals/`. Use
  `--replay-originals` for offline rebuilds after schema/projection updates or
  local-only projection of already-downloaded archives without pulling newer
  upstream dates.
- Keep `source_build_time` from `meta.json` when present
  (`time_basis = "build_time"`). When `meta.json` or `build_time` is absent,
  record the dated vendor archive label (`archive_date`,
  `time_basis = "archive_date"`) rather than today's fetch date or an inferred
  in-game effective time. See the [data dictionary](data_dictionary.md#reference-data).

## Order Snapshots

Everef market orders (`eve-ingest everef market-orders`) and Everef's archived
Fuzzwork order sets (`eve-ingest everef fuzzwork-orders`) are manual CLI-only
capabilities. Neither is scheduled or exposed as an Airflow DAG.

1. For each date in `[start_date, end_date]`, list available snapshot files from
   Everef's daily HTML directory index (HTTP 404 yields an empty day).
2. For each discovered snapshot:
   - If both the compressed original and typed Parquet already exist in storage,
     skip with zero HTTP downloads.
   - If the compressed original exists without typed Parquet, validate and
     project the retained original to typed Parquet without re-downloading.
   - Otherwise download the archive to job-local scratch, validate it (strict
     schema types, non-null unique `order_id` within the snapshot, and for
     Fuzzwork an exact `order_set_id` match against the filename), publish the
     original, then publish the typed `zstd` Parquet under
     `source_date={YYYY-MM-DD}/`.
3. Snapshot identity is preserved in storage (`snapshot_time` for Everef market
   orders; `(order_set_id, snapshot_time)` for Fuzzwork). Replaying the same
   snapshot does not duplicate rows; an order appearing in a later snapshot is a
   separate observation, not a replacement.

## Curated Publication

1. In `daily_market_refresh` (scheduled daily via `EVE_MARKET_DAILY_SCHEDULE`,
   default `0 14 * * *` UTC), run `refresh_market_history` (`pool_slots=1`,
   `retries=2`) and `sync_current_references` (`pool_slots=1`, `retries=2`) in
   parallel before `publish_market_marts` (`pool_slots=2`). If either upstream
   refresh fails after retries, `publish_market_marts` does not run and
   `curated/market-marts/latest.json` remains unchanged. Successful input writes
   need not roll back and are reused on retry.
2. `eve-transform publish-marts` reads `state/everef/market-history/accepted-counts.json`,
   stages all accepted `typed/everef/market-history/*.parquet` once into
   job-local scratch, and runs a single `dbt build --target parquet` over
   `+mart_curated_daily_prices +mart_curated_trade_volume` in scratch DuckDB
   (requiring no originals, reference history, order snapshots, or analytical
   catalog).
3. Export both tested marts as sorted `zstd` Parquet, verify readability and
   matching `(market_date, region_id, type_id)` key sets in both directions,
   upload both files under `curated/market-marts/builds/{build_id}/`, and
   atomically replace `curated/market-marts/latest.json` last. A failed build,
   test, or upload leaves the previous manifest and both referenced files
   readable.
4. Publishing a new build never overwrites or immediately deletes the prior
   build's files; unreferenced builds older than the grace window
   (`--prune-older-than-hours`, default `24`) are pruned afterward. Readers
   resolve `latest.json` once per logical read and never consume scratch files
   or glob build directories.

For file identities and retention, see [Storage Layout](storage_layout.md).
