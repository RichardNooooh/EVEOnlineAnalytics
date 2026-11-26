# Architectural Decision Records

This directory contains the project's Architectural Decision Records (ADRs).

## What Lives Here

- one Markdown file per decision
- filenames in the form `adr-###-short-name.md`
- analytics workload decisions owned by `eve-market-analytics`

## Current Scope

The checked-in ADRs document the major analytics-repository design choices for
`eve-market-analytics`, including:

- market data source selection
- workload tool choices and explicit exclusions
- explicit Python ingestion replacing Airbyte
- custom Everef ingestion boundary and archive discovery contract
- DuckDB as local/transient compute rather than shared durable storage
- S3-first Parquet and paired publication of the two validated marts
- ML problem framing and deferred streaming scope

## Reading Order

Start with the higher-impact workload records if you need project context quickly:

1. [ADR-013: S3-first Parquet publication](adr-013-s3-first-parquet-publication.md)
2. [ADR-003: Workload tool choices](adr-003-tool-choice.md)
3. [ADR-005: Everef ingestion boundary](adr-005-everef-ingestion-boundary.md)
4. [ADR-002: EVE Online data sources](adr-002-data-sources.md)

ADRs 006–009 and 012 record earlier storage, acquisition, and publication decisions.
