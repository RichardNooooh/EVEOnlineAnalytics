# eve-market-analytics

An end-to-end data engineering and analytics portfolio project for a virtual
economy. It ingests Everef market history and manufacturing references, then
uses dbt to build and test daily price and trade-volume marts.

## Data Flow

The accepted [Parquet cutover](docs/adr/adr-013-s3-first-parquet-publication.md)
uses private S3 by default, with `--local` for an AWS-free filesystem run.
Python ingestion retains compressed originals and publishes typed Parquet.
Airflow schedules ingestion and dbt, which runs in scratch DuckDB. Both marts
become visible together after their tests pass.

## Review the Pipeline

The [Compose runbook](infra/local/README.md) defines the cutover check: start
with an empty local data directory, ingest one month of market history, build and
test both marts, then query the published Parquet in standalone DuckDB. It also
describes the full historical backfill separately.

## Repository Map

- [Ingestion](ingestion/README.md): source acquisition, validation, and file publication
- [Dataset contracts](datasets/contracts/): published price and trade-volume marts
- [Transformation](transformation/README.md): dbt models, tests, and DuckDB inspection
- [`orchestration/`](orchestration/): Airflow DAGs
- [Evidence](bi/README.md): BI presentation
- [Experiments](experiments/README.md): notebooks and retained evidence
- [Architecture](docs/architecture.md) and [runtime contract](docs/runtime_contract.md)
