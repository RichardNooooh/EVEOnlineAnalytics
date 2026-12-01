---
status: accepted
date: 2025-08-16
tags:
  - data
amended:
  - 2026-11-26
---

# ADR-002 - EVE Online Data Sources

## Context

The project requires historical and live EVE Online market data. Two primary public data sources exist:
[everef.net](https://everef.net), which archives historical market data, and the official EVE ESI (ESI)
API, which provides live and recent market data per region and item type. No other authoritative sources
exist for EVE market data at this fidelity.

## Decision

Use both sources in combination.

- **everef.net** is the source for historical daily market CSVs, unified reference
  extracts, and archived order snapshots. Only market history and reference data
  are collected daily by this workload. Order snapshots are manual.
- **The EVE ESI API** is the source of truth for live and near-real-time data: market history by region/type
  and current order snapshots per region.
- **Primary region focus:** The Forge (`region_id: 10000002`), which contains the Jita trade hub - the
  largest and most liquid market in EVE Online.

## Rationale

- everef.net provides a depth of historical coverage that the ESI API does not - the ESI's market history
  endpoint returns up to 13 months of daily history per item, while everef.net archives data going back much
  further. This historical depth is necessary to train ML models with enough examples of genuine anomalies
  (price spikes, volume spikes, supply shocks, suspected manipulation).
- The ESI API is the authoritative source for current orders and recent history, and is necessary for the
  operational (live) portion of the pipeline. everef.net's snapshots lag behind ESI by definition.
- Using both sources in parallel covers the full temporal range of the data product: historical batch loads
  from everef.net, live/incremental loads from ESI.

**Known constraints and processing considerations:**

- **ESI rate limit:** 300 requests/minute. Ingestion scripts must implement rate limiting and backoff.
- **ESI `average` field semantics:** The `average` field in ESI's market history response should be treated as a
  **volume-weighted average price (VWAP)**. The in-game client labels the corresponding value as `median`, and
  [esi-issues #451](https://github.com/esi/esi-issues/issues/451) tracks the long-standing client/API naming
  discrepancy. The local Gleaned Static validation sample in `experiments/esi-average-field-validation/` is the
  primary project evidence for the VWAP interpretation. The API field name should be preserved at ingest and
  documented internally as VWAP to avoid misleading downstream consumers and model features.
- **everef.net historical data validation:** The bulk CSV and JSON archives from everef.net require careful
  validation on ingest. Records can be malformed or contain structurally invalid JSON (e.g., truncated files,
  encoding issues, schema drift across archive epochs). A validation step - checking structural integrity, required
  field presence, and type conformance before loading - is mandatory and must fail loudly on corrupt records rather
  than silently skipping or coercing them. This is not optional hygiene; bad records propagating into the warehouse
  corrupt feature engineering downstream.

## Alternatives considered

- *ESI only:* Would limit historical depth to ~13 months per item and miss the richer archive coverage needed for
  ML training. Not viable as a standalone source.
- *Third-party market sites (e.g., Janice, evemarketer):* These are consumer-facing tools, not data APIs. They do
  not expose bulk historical data at the granularity required.

## Amendments

- 2026-11-26 - Record the [daily and manual Everef scope](../data_lifecycle.md).
  ESI remains a source choice for future live ingestion, not a scheduled input.
