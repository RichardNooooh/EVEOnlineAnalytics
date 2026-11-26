# Evidence App

Evidence presents daily prices and trade volume from the curated market marts.
It is a read-only presentation layer, not a publisher or a reader of dbt
scratch databases.

The [price](../datasets/contracts/curated_daily_prices.md) and
[volume](../datasets/contracts/curated_trade_volume.md) contracts describe the
inputs. For the Parquet workflow, consumers resolve `latest` once and use both
paths from the same manifest. The Evidence app does not yet read that manifest;
use standalone DuckDB to inspect the Parquet outputs as described in the
[Compose runbook](../infra/local/README.md).
