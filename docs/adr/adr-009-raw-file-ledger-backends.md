---
status: superseded
superseded_by: ADR-013
date: 2026-05-13
tags:
  - data
  - ingestion
  - postgresql
amended: []
---

# ADR-009 - Raw Source-File Ledger Backends

Superseded by [ADR-013](adr-013-s3-first-parquet-publication.md).

## Context

Raw source-file acquisition records cache hits, downloads, checksums, source metadata,
failed acquisitions, and pruning decisions before dlt publishes analytical tables into
DuckLake. This ledger is source acquisition metadata, not the DuckLake table catalog and
not a dataset publication manifest.

Supported ingestion runtime is the Airflow Docker Compose harness in `infra/local/` and
future platform-managed Airflow deployments. Those multi-container runtimes need a
database endpoint instead of a writable SQLite file, and the project already treats
PostgreSQL as durable metadata infrastructure for production-style services.

## Decision

Use PostgreSQL for the raw source-file ledger.

- Airflow Docker Compose uses PostgreSQL through `--raw-ledger-url`.
- Future k3s/Airflow ingestion pods should pass `--raw-ledger-url` from their job
  configuration or secrets.
- The raw-file ledger remains single-writer for the relevant acquisition scope.
- The raw-file ledger is separate from the DuckLake catalog and from durable analytical
  table state.

## Consequences

### Positive

- PostgreSQL reuse keeps durable metadata technology consistent with Airflow and
  DuckLake production-style catalog choices.
- Configuration is explicit: one canonical ledger URL points at the PostgreSQL ledger.

### Negative

- Operators must provision and back up another PostgreSQL database or schema for
  ingestion runs.
- Docker Compose users with an existing Postgres volume must reset the volume or create
  the `raw_files` database and user manually, because Postgres init scripts run only on
  first initialization.
- The database backend does not by itself remove the single-writer acquisition contract.
- The SQLAlchemy `create_all` bootstrap creates the raw-object version-number uniqueness
  constraint only for new ledger schemas. It is not a migration system and will not add
  `raw_object_versions_unique_object_version_number` to existing PostgreSQL ledgers.
  Existing ledgers must be manually migrated after checking for duplicate
  `(raw_object_id, version_number)` rows before relying on version-number uniqueness.

## Alternatives Considered

- *SQLite everywhere:* Rejected because supported ingestion runs are multi-container and
  must not depend on mutable SQLite files.
- *SQLite for local development only:* Rejected because supported ingestion development
  happens through the Airflow Docker Compose runtime rather than direct host execution.
- *DuckLake catalog as raw acquisition ledger:* Rejected because source acquisition
  metadata has different lifecycle and semantics than analytical table publication.
- *SQLAlchemy and migrations now:* Deferred. Current ledger operations are small enough
  for direct DB-API implementations. A migration tool can be introduced if schema
  evolution becomes non-trivial.
