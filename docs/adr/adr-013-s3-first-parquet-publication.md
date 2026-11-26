---
status: accepted
date: 2026-11-26
tags:
  - storage
  - parquet
  - airflow
supersedes:
  - ADR-001
  - ADR-008
  - ADR-009
  - ADR-012
---

# ADR-013 - S3-first Parquet publication

## Context

Everef republishes complete market-date archives with additional keys. The
pipeline can replace one validated file rather than merge individual rows.
Reference extracts and order snapshots also arrive as discrete files. Since
one Airflow deployment can serialize input writers and the mart build, the
workload does not require an analytical catalog or a separate acquisition
database.

## Decision

- Published Parquet is the analytical system of record. Private S3 is the
  default; `--local` selects the same logical layout on the filesystem.
  Retain compressed originals separately for replay.
- Use explicit Python ingestion and dbt with job-local DuckDB. Remove dlt,
  DuckLake, and the acquisition ledger. PostgreSQL stores Airflow metadata only.
- Route canonical S3 writes through one Airflow deployment. Market and
  reference writes, including backfills, take turns with the mart build.
- Compare accepted market counts with Everef's `totals.json`. Identify
  references by their source extract time and content hash. Record downloads
  and failures in Airflow logs.
- Build and test both market marts before publishing a single `latest`
  manifest. Failed ingestion, transformation, or upload leaves the previously
  published pair visible. This is not permanent export versioning.

## Consequences

Disposable homelab jobs can publish to S3; the Compose reviewer workflow uses
the same pipeline without AWS credentials. Full dbt builds scan typed Parquet
on temporary scratch instead of rereading compressed originals. There is no
transaction across a whole input backfill; standalone readers of typed inputs
may see files from different refreshes. Readers that need a consistent mart
pair resolve `latest` once and use both locations from it.

See [Storage Layout](../storage_layout.md) and
[Data Lifecycle](../data_lifecycle.md) for the publication contracts.

## Alternatives considered

- **DuckLake with PostgreSQL:** provides a transactional analytical catalog at
  the cost of extra durable state, locks, and bootstrap requirements.
- **Filesystem only:** simple locally, but ties durable data to the host. Keep
  it as an explicit alternative for local runs.
- **Managed warehouse as canonical storage:** would make ordinary ingestion
  and exploration depend on a warehouse account. An on-demand exercise can
  consume the same Parquet without changing the canonical store.
