# Data Lifecycle

## Market History

1. Compare Everef's [`totals.json`](https://data.everef.net/market-history/totals.json)
   with the accepted row-count index. The daily refresh checks every listed date
   from **2022-06-01** onward and selects dates with no accepted file or an
   increased source count. Unlisted dates are not failures. The observed delay
   before dates stop growing is not a cutoff.
2. For each selected date, obtain the compressed original and parse it into typed
   Parquet. Every row must match the filename date. Within that file,
   `(region_id, type_id)` must be non-null and unique.
3. Keep one accepted original and one typed Parquet file for the date. A valid
   update that adds rows is accepted even if it falls short of the advertised
   count. Log the mismatch; the next refresh will compare the date again. Never
   replace an accepted file with a smaller one.
4. Advance the index only after the files are published, using the actual
   accepted row count. If the job stops before updating the index, a retry may
   repeat the work rather than skip an unpublished file.

Everef adds previously missing `(date, region_id, type_id)` keys rather than
changing or removing existing rows. The count comparison relies on that source
contract; it would not detect same-count edits. See the
[archive comparison](../experiments/everef/market_history_revisions/README.md).

## Reference Extracts

- Download the full Everef `latest` archive daily, even when identical bytes
  were downloaded before. Log the fetch time and hash in Airflow.
- Backfill available unified reference extracts from **2023-04-29** onward.
  A date missing from the upstream index is not a locally missing daily
  observation. Do not fill gaps or ingest older CCP SDEs as part of this history.
- Retain one compressed original per distinct content hash. Publish the
  manufacturing and historical type/group publication data for that extract
  together. Do not expose a partial extract as accepted.
- Keep the source extract time with its snapshot. For an undated extract with
  no build time, record the observation time as such, not as a source build or
  in-game effective time. See the [data dictionary](data_dictionary.md#reference-data).

## Order Snapshots

Everef market orders and Everef's archived Fuzzwork order sets are manually
runnable, not scheduled. Preserve snapshot identity in storage. Replaying the
same snapshot must not duplicate rows; an order appearing in a later snapshot
is a separate observation, not a replacement.

## Curated Publication

1. Finish daily ingestion before starting the build. If a selected market
   update or the daily reference download fails after retries, leave `latest`
   unchanged. Successful input writes need not roll back.
2. Read accepted typed inputs into job-local scratch. Build
   `curated_daily_prices` and `curated_trade_volume` across all accepted market
   dates. Run both marts' dependency tests before publication.
3. Upload both validated outputs, then replace `latest` in one operation. A
   failed build, test, or upload must leave the previous pair readable.
4. Readers resolve `latest` once per logical read. They do not consume
   unpublished objects or dbt work databases.

For file identities and retention, see [Storage Layout](storage_layout.md).
