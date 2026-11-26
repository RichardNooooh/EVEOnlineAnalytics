---
status: superseded
date: 2026-03-28
tags:
  - tools
amended:
  - 2026-04-13
  - 2026-05-10
superseded_by: ADR-007
---

# ADR-006 - Superseded: DuckDB as Primary Warehouse

## Context

The project originally needed a zero-cost analytical store for dbt transformations,
ML feature engineering, and local development. DuckDB was chosen early because it is
embedded, fast, and simple to operate.

## Original Decision

ADR-006 originally established DuckDB as the primary warehouse, with a shared writable
`.duckdb` file placed on NFS-backed persistent storage.

## Current Status

This ADR was superseded by ADR-007, later refined by ADR-008. The current
contract is [ADR-013](adr-013-s3-first-parquet-publication.md): published
Parquet is canonical, DuckDB is transient compute, and no shared writable
`.duckdb` warehouse is used.

## Historical Rationale

The original decision was reasonable at the time because DuckDB offered:

- zero license cost
- no server process to manage
- strong analytical performance for the planned market-data scale

What changed was not DuckDB's usefulness as a compute engine. What changed was the
storage contract. Shared mutable database files on RWX storage make publication,
concurrency, and recovery semantics less explicit than a dataset-oriented design with
single-writer publication rules.

## Amendments

- 2026-04-13 - Superseded by ADR-007
  - ADR-007 replaces the shared DuckDB warehouse contract with a single-writer dataset
    publication architecture. DuckDB remains in the stack only as local or transient
    compute, not as cluster-shared writable storage.

- 2026-05-10 - Refined by ADR-008
  - ADR-008 adopts DuckLake as the canonical lakehouse table format. Parquet remains
    the physical data file format underneath DuckLake.
