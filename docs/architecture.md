# Architecture

[ADR-013](adr/adr-013-s3-first-parquet-publication.md) records the storage decision.
The runtime contract below describes the Parquet cutover, not the status of its implementation.

## Storage and Compute

- **Storage:** Typed input and curated Parquet are the analytical system of record.
  Private S3 is the default. `--local` selects the same logical layout on the
  filesystem and needs no AWS credentials. Retain compressed originals for replay.
- **Compute:** Python handles source-specific ingestion. DuckDB queries Parquet
  and runs dbt in job-local scratch. No shared writable `.duckdb` file.
- **Orchestration:** One Airflow deployment owns canonical S3 writes. PostgreSQL
  stores Airflow metadata only.

## Data Flow

```text
Everef -> Airflow + Python ingestion -> compressed originals (replay)
                                   \-> typed input Parquet
                                            |
                                     job-local DuckDB + dbt
                                            |
                                     tested mart Parquet
                                            |
                                    latest (both marts)
                                            |
                                      read-only consumers
```

Scheduled ingestion refreshes market history and reference data. Everef and
Fuzzwork order snapshots are separate, manual jobs. The daily dbt build selects
both market marts and their dependencies and tests, across all accepted market
dates. It does not need to parse source archives or ingest order books.

## Single-Writer Rule

Airflow queues market/reference backfills, daily ingestion, and mart builds so
an input writer cannot replace files during a build. This applies across DAGs,
not just to overlapping runs of a single DAG. Run manual canonical writes
through the same Airflow deployment. An order-book job writes separate datasets
that are not inputs to these marts.

## Publication Semantics

Market files replace one validated date at a time; reference data preserves
whole extracts; order files represent individual snapshots. A backfill is not a
transaction across dates. The curated pair has one publication boundary: both
mart files must be readable and tested before publishing `latest`. Failed
refreshes and builds leave the previous pair visible.

See the [lifecycle](data_lifecycle.md) for selection, validation, and failure
rules and the [storage layout](storage_layout.md) for files and reader behavior.

## Runtime Boundary

`eve-market-analytics` owns the DAGs, ingestion, tests, data contracts, and
[Compose reviewer workflow](../infra/local/README.md). The workload can run
in standalone Compose or in an Airflow deployment that meets the
[runtime contract](runtime_contract.md).
