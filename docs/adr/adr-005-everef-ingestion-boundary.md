---
status: accepted
date: 2026-04-11
tags:
  - ingestion
  - everef
  - dlt
amended:
  - 2026-11-26
---

# ADR-005 - Use a Custom Everef Ingestion Boundary

## Context

Everef market archives live at deterministic HTTPS paths such as:

`https://data.everef.net/market-history/{year}/market-history-{YYYY-MM-DD}.csv.bz2`

The project evaluated whether `dlt.sources.filesystem` could be the canonical discovery
mechanism for those archives. Exact known file paths work, but wildcard and recursive
HTTP discovery do not behave reliably enough for canonical acquisition.

Validation against the Everef market-history endpoint showed:

- exact known file access returned usable metadata through `dlt.sources.filesystem`
- year-level wildcard discovery surfaced files with `fsspec` metadata where `size=None`
- the current `dlt` filesystem wrapper then failed while constructing `size_in_bytes`
- recursive discovery from the endpoint root returned zero files

This is evidence for a broader source-boundary decision, not only a tooling limitation.
Everef ingestion also requires deterministic URL construction, explicit HTTP probe
metadata, endpoint-specific archive parsing, source-specific validation, handling late
archive revisions, and publication under the repository's single-writer contract.

## Decision

Use a custom Everef ingestion boundary for archive acquisition and publication handoff.
Do not treat `dlt.sources.filesystem` wildcard or recursive HTTP listing as the canonical
Everef archive discovery mechanism.

The custom Everef boundary owns:

- endpoint definitions, date iteration, and deterministic URL construction
- source discovery and the market-history row-count comparison
- endpoint-specific parsing for compressed files and archives
- source-specific validation, missing-file policy, and late-revision detection
- handoff to the file publication rules in [ADR-013](adr-013-s3-first-parquet-publication.md)

Everef ingestion uses explicit Python jobs, not a generic filesystem crawler.

Every custom abstraction must either represent an Everef-specific source concept or a
project-specific publication contract. Generic concerns should remain delegated to
established libraries.

## Consequences

### Positive

- Acquisition behavior matches the source's deterministic URL contract.
- The accepted row-count index supports skip logic without reopening every market file.
- Archive parsing and validation stay close to Everef-specific semantics.

### Negative

- The project maintains source-specific acquisition and parsing code.
- More behavior must be tested in the custom ingestion package.

- Exact known Everef files remain accessible through standard HTTP tooling.

## References

- [Architecture](../architecture.md)
- [Ingestion guide](../../ingestion/README.md)
- [ADR-013](adr-013-s3-first-parquet-publication.md)
- https://dlthub.com/docs/dlt-ecosystem/verified-sources/filesystem
- https://filesystem-spec.readthedocs.io/en/latest/api.html
