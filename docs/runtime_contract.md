# Runtime Contract

The same ingestion and build containers can run under standalone Compose or
any Airflow deployment that meets this contract.

## Storage and Services

| Runtime input | Canonical S3 mode | `--local` mode |
|---|---|---|
| Durable data | Private S3 bucket and workload prefix | Writable data directory mounted into job containers |
| Storage access | Airflow job identity can read and publish within the workload prefix; consumers get read-only access as needed | Docker containers use the local mount; no AWS credentials |
| PostgreSQL | Airflow metadata only | Airflow metadata only |
| Scratch | Job-local temporary storage for ingestion and DuckDB | Same |

Archives and typed Parquet are the durable data. A mounted writable
`.duckdb` file, an analytical catalog database, and an acquisition database
are not runtime inputs. Job logs, including actual reference download events,
follow Airflow's logging retention.

## Scheduling and Ownership

- Use one Airflow deployment to schedule daily refreshes and trigger manual
  writes to the canonical S3 prefix. Do not run a second deployment or a
  standalone container writer against that prefix.
- Provision a 2-slot writer pool (`EVE_MARKET_WRITER_POOL`, defaulting to
  `canonical_market_writer`, `slots=2`). Market-history and reference ingestion
  write disjoint prefixes and each acquire `pool_slots=1` (allowing them to run
  in parallel), while the mart build acquires `pool_slots=2` so ingestion and
  mart builds remain mutually exclusive. The daily job builds only the two
  market marts and their required dependencies and tests.
- Keep manual order-book jobs as standalone CLI capabilities
  (`eve-ingest everef market-orders` and `eve-ingest everef fuzzwork-orders`),
  outside Airflow and outside `canonical_market_writer`.
- Run each job on a container image built from the workload repo. Compose can
  use local development images; deployed runs should use immutable image
  references. Pass runtime settings and credentials independently of the image.

## Deployment Responsibilities

This repo owns the data contracts, job code and images, DAGs, and
[local reviewer workflow](../infra/local/README.md). A deployment provides
Airflow, its metadata database, storage access, and job-local scratch.

See [Architecture](architecture.md), [Storage Layout](storage_layout.md), and
[Data Lifecycle](data_lifecycle.md).
