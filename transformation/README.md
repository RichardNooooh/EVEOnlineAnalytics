# Transformation

dbt defines and tests the market models. In the
[Parquet publication contract](../docs/data_lifecycle.md#curated-publication),
Airflow builds both market marts and their dependencies over all accepted market
dates in job-local DuckDB. Study-panel and order-book models are not part of the
daily selection.

## Published Outputs

| Dataset | dbt model |
|---|---|
| [`curated_daily_prices`](../datasets/contracts/curated_daily_prices.md) | `mart_curated_daily_prices` |
| [`curated_trade_volume`](../datasets/contracts/curated_trade_volume.md) | `mart_curated_trade_volume` |

The daily build reads typed market Parquet, not the original compressed CSVs.
Intermediate relations and dbt tests run on scratch. The publication job
writes both marts as Parquet after tests pass, then updates `latest` once.
See the [Compose runbook](../infra/local/README.md) for the cutover check.

## Inspect Published Parquet

For the filesystem outputs, read `latest` once and pass its two paths to
standalone DuckDB. No dbt work database or Airflow database is needed. For
example, replace `price.parquet` and `volume.parquet` with those paths:

```sql
select min(market_date), max(market_date), count(*)
from read_parquet('price.parquet');

select min(market_date), max(market_date), count(*)
from read_parquet('volume.parquet');
```

## Model Development

Run SQL tooling from `transformation/`:

```bash
uv run dbt deps --profiles-dir .
uv run sqlfluff lint . --ignore-local-config --config .sqlfluff.dbt
uv run dbt parse --profiles-dir . --no-partial-parse
```

`.sqlfluff.dbt` is the CI lint configuration. Keep source and model descriptions
with their YAML properties; document grain, units, and derivations where they
are defined. In particular, `average` and `vwap_price` mean volume-weighted
average price, not median price.

The [Forge study panel](../docs/data_dictionary.md#frozen-forge-study-panel)
uses `seeds/forge_study_panel.csv` for membership and category assignments.
