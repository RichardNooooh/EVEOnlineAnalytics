# `curated_trade_volume`

## Purpose

BI-facing daily trade-volume mart published from
`transformation/models/marts/mart_curated_trade_volume.sql`.

Read-only consumers open the published Parquet selected by the shared mart manifest.

## Publication Contract

- layer: curated
- dataset name: `curated_trade_volume`
- storage: published Parquet, private S3 by default or filesystem with `--local`
- writer: the Airflow-controlled build and publication job
- discovery: resolve `latest` once to obtain this mart and `curated_daily_prices`

## Grain And Keys

- grain: one row per `(market_date, region_id, type_id)`
- uniqueness expectation: no duplicate rows for `(market_date, region_id, type_id)`
- publication scope: the complete mart, published together with `curated_daily_prices`
- common reader filters: `market_date`, `region_id`, `type_id`

## Upstream Inputs

- source publication: typed market-history Parquet
- intermediate curated fact: `fact_market_history`
- publishing model: `mart_curated_trade_volume`
- semantic dependency: ESI `average` is treated as VWAP, not median

## Columns

| Column | Type | Meaning |
|---|---|---|
| `market_date` | date | Observation date for market history row. |
| `region_id` | bigint | Market region identifier. |
| `type_id` | bigint | Item type identifier. |
| `traded_units` | bigint | Daily traded unit volume. |
| `order_count` | bigint | Count of market orders for `market_date`. |
| `total_isk_traded` | double | Derived total ISK traded for market date. |
| `average_isk_per_order` | double | Derived average ISK traded per order. |

## Publication Steps

1. Build `fact_market_history` and both marts in scratch DuckDB from accepted inputs.
2. Run the relevant dbt tests before publication.
3. Write both Parquet outputs, then update the single `latest` manifest.

A failed build or upload leaves the previously published pair visible. Readers
use the manifest, not scratch relations or a glob over candidate outputs.

## Related Docs

- `docs/architecture.md`
- `docs/data_lifecycle.md`
- `docs/storage_layout.md`
- `docs/runtime_contract.md`
- `docs/data_dictionary.md`
