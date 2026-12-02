# Data Dictionary

## Purpose

This document describes source fields and the grain of the published Parquet datasets.

## Source: ESI Market History

Fields returned by `GET /markets/{region_id}/history/?type_id={type_id}`:

| Field | Type | Notes |
|---|---|---|
| `average` | numeric | Volume-weighted average price (VWAP), despite in-game client median labeling |
| `date` | date | Observation date |
| `highest` | numeric | Highest observed price |
| `lowest` | numeric | Lowest observed price |
| `order_count` | integer | Count of market orders |
| `volume` | integer | Traded volume |

## Critical Quirk

The ESI `average` field should be documented as a **volume-weighted average price
(VWAP)** throughout the project. The in-game client labels the corresponding value as
`median`, but this project treats the API field semantics as VWAP. See
`experiments/esi-average-field-validation/` for the Gleaned Static sample that
validates `average = total ISK traded / total units traded` on low-volume rows.

## Typed Input Contracts

### `raw_market_history`

One row per `(date, region_id, type_id)` in the published dataset. Each input and
typed Parquet file represents one market date across all regions. Ingestion
checks that each row's date equals the filename date and that `(region_id,
type_id)` is non-null and unique in the file. It keeps the source names for
`average`, `highest`, `lowest`, `order_count`, and `volume`.

Everef republishes a date to add missing keys, not to edit or remove existing
rows. The publisher replaces the complete accepted date file; the row-count
index stores the actual accepted count per date, not row-level provenance.

### `raw_market_orders`

Typed `zstd` Parquet representation of Everef market order snapshots, stored
under `typed/everef/market-orders/source_date={YYYY-MM-DD}/market-orders-{snapshot_time}.parquet`
(manual CLI-only capability; not scheduled or exposed in Airflow).

Upstream source format and schema versions:

- Everef publishes snapshot archives under
  `/market-orders/history/{YYYY}/{YYYY-MM-DD}/market-orders-{YYYY-MM-DD}_{HH-MM-SS}.v3.csv.bz2`.
- The `.v3` filename suffix denotes Everef's current CSV schema version (16
  columns, including `http_last_modified`, `station_id`, `region_id`, and
  `constellation_id`). Older 2018–2019 `.v1` and `.v2` archives lacked those
  enrichment columns; ingestion exclusively matches and parses `.v3` snapshots.

Contract elements:

- Grain within one snapshot file: one row per unique non-null `order_id`.
- Typed columns: `order_id`, `type_id`, `location_id`, `system_id`,
  `station_id`, `region_id`, `constellation_id`, `is_buy_order`, `price`,
  `volume_remain`, `volume_total`, `min_volume`, `duration`, `range`, `issued`
  (UTC), `http_last_modified` (UTC), and `snapshot_ts` (UTC timestamp derived
  from the filename), partitioned by `source_date={YYYY-MM-DD}`.
- Legacy placeholder columns (`expires`, `reported_by`, `source_ref_id`) are
  not emitted.
- Dataset class is snapshot-oriented: snapshot identity comes from the source
  timestamp (`snapshot_time`), so replaying the same snapshot does not publish
  duplicate rows while an order appearing in a later snapshot is preserved as a
  separate observation.

### `raw_fuzzwork_orders`

Typed `zstd` Parquet representation of Fuzzwork order-set snapshots archived by
Everef, stored under
`typed/everef/fuzzwork-orders/source_date={YYYY-MM-DD}/fuzzwork-orderset-{order_set_id}-{snapshot_time}.parquet`
(manual CLI-only capability; not scheduled or exposed in Airflow).

Upstream source format and `order_set_id`:

- Everef mirrors Fuzzwork's headerless gzipped TSV dumps under
  `/fuzzwork/ordersets/{YYYY}/{YYYY-MM-DD}/fuzzwork-orderset-{order_set_id}-{YYYY-MM-DD}_{HH-MM-SS}.csv.gz`.
- `order_set_id` is Fuzzwork's upstream monotonically increasing scrape batch
  identifier, embedded in both the archive filename and column 13 of every TSV
  row (not an internally generated ID). Ingestion validates that every row's
  `order_set_id` matches the filename's `order_set_id`.

Contract elements:

- Grain within one snapshot file: one row per unique non-null `order_id`.
- Typed columns: `order_id`, `type_id`, `issued` (UTC), `is_buy_order`,
  `volume_remain`, `volume_total`, `min_volume`, `price`, `location_id`,
  `range`, `duration`, `region_id`, `order_set_id`, and `snapshot_ts` (UTC
  timestamp derived from the filename), partitioned by
  `source_date={YYYY-MM-DD}`.
- Legacy `source_ref_id` is not emitted.
- Dataset class is snapshot-oriented: snapshot identity is
  `(order_set_id, snapshot_time)`, so replaying the same snapshot does not
  publish duplicate rows.

## Reference Data

Use the latest accepted complete extract (pointed to atomically by
`typed/everef/reference-data/latest.json`) for ordinary dimensions: `types`,
`regions`, `groups`, `categories`, `market_groups`, and `meta_groups`, plus
current `published` flags. Natural keys are `type_id`, `region_id`, `group_id`,
`category_id`, `market_group_id`, and `meta_group_id`. A backfilled older
extract never replaces `latest.json` or current dimensions. `types.category_id`
is nullable for 2023 archive compatibility, and unreleased Hoboleaks
null-`type_id` `type_materials`-only stubs are filtered and logged during
projection. Empirical validation across all 907 historical archives
(`2023-04-29` – `2026-10-30`) is recorded in
[`experiments/everef/reference_data_exploration.py`](../experiments/everef/reference_data_exploration.py).

### Manufacturing and publication history

Retain the available unified Everef extracts starting **2023-04-29**. Each
distinct extract is indexed in `typed/everef/reference-data/extracts.parquet`
with its `archive_date`, outer `.tar.xz` `extract_hash`, `source_build_time`
when available (`time_basis = "build_time"`), or `archive_date` fallback
(`time_basis = "archive_date"`), completeness flag (`is_complete`), and
canonical core hashes (`manufacturing_hash`, `type_publication_hash`,
`group_publication_hash`). Keep fetch events in Airflow logs. Source dates
refer to extracts, not verified in-game effective dates; missing extracts are
not fabricated observations.

#### Early 2023 archive member coverage

Upstream Everef unified archives added member files incrementally during 2023
(strictly monotonic — no tracked member ever disappeared after debuting, aside
from a single-day `2024-06-12` empty `meta_groups.json = {}` build glitch that
the validator rejects for `latest`). Raw acquisition and historical projection
retain all available archives from **2023-04-29** onward without skipping
partial early builds:

| Archive dates (2023) | Observed core members present | Notable absent members |
|---|---|---|
| `2023-04-29` | `types.json` | No `meta.json`, `groups.json`, `categories.json`, `market_groups.json`, `meta_groups.json`, `blueprints.json`, or `regions.json` |
| `2023-04-30` – `2023-05-26` | `types.json`, `meta.json` (plus `dogma_attributes.json` on `05-26`) | No `groups.json`, `categories.json`, `market_groups.json`, `meta_groups.json`, `blueprints.json`, or `regions.json` |
| `2023-05-29` – `2023-06-10` | `types.json`, `groups.json`, `categories.json`, `market_groups.json`, `meta.json` | No `meta_groups.json`, `blueprints.json`, or `regions.json` |
| `2023-06-11` – `2023-06-17` | Adds `meta_groups.json` | No `blueprints.json` or `regions.json` |
| `2023-06-18` – `2023-10-01` | Adds `blueprints.json` | No `regions.json` |
| `2023-10-02` onward | All six ordinary dimensions (`types`, `groups`, `categories`, `market_groups`, `meta_groups`, `regions`) plus `blueprints.json` and `meta.json` | Complete 7-member core set |

| Typed history | Grain within one extract | Contents |
|---|---|---|
| Manufacturing activities | `(blueprint_type_id, activity)` | Manufacturing-only (`activity = "manufacturing"`), `max_production_limit`, `manufacturing_time`, `material_count`, `product_count`; preserves 0-material and 0-product manufacturing activities while omitting non-manufacturing-only blueprints (e.g., reaction/invention) |
| Materials | `(blueprint_type_id, activity, material_type_id)` | Positive base `quantity` consumed per run |
| Products | `(blueprint_type_id, activity, product_type_id)` | Positive base `quantity` produced per run |
| Item publication status | `type_id` | Source `group_id` and non-null `published` boolean |
| Inventory group publication status | `group_id` | Non-null `published` boolean |

Keep explicit false flags distinct from a type or group absent from an extract.
Select one full extract before joining recipes and publication flags, and keep
blueprint type identity: more than one blueprint can connect the same input
and output types. A static recipe does not describe an owner's individual
blueprint copy or researched efficiency. The retained originals contain other
activities; typed recipe history is manufacturing-only.

#### Type and inventory-group publication findings

A local profile of the latest reference extract available on 2026-09-04 found
52,865 item types with these type and inventory-group publication states:

| Type published | Inventory group published | Type count |
|---|---|---:|
| true | true | 26,823 |
| true | false | 158 |
| false | true | 9,758 |
| false | false | 16,126 |

The 158 published types assigned to unpublished inventory groups were primarily
mission, environmental, obsolete, NPC, tutorial, or other special-purpose game
objects. Only five had a non-null market-group assignment:

| Type ID | Type | Inventory group |
|---:|---|---|
| 35912 | Standup Cynosural Field Generator I | Structure FLEX Service Module |
| 35913 | Standup Conduit Generator I | Structure FLEX Service Module |
| 35914 | Standup Cynosural System Jammer I | Structure FLEX Service Module |
| 36949 | Coalesced Element Blueprint | Unknown Blueprint |
| 60771 | Nephrite | AIR Ore Asteroid Resources |

These five are tutorial, unused, or extremely rarely traded items without useful
coverage for the planned market analysis. The market-analysis reference population
therefore requires both the item type and its inventory group to have
`published = true`.

Inventory groups and market groups remain separate classification namespaces:
inventory groups classify what an item is, while the recursive market-group tree
classifies where it appears in the market browser. Supporting relationship and
namespace evidence is recorded in
[`experiments/everef/endpoint-exploration.ipynb`](../experiments/everef/endpoint-exploration.ipynb).

## Curated Dataset Contracts

### Frozen Forge study panel

`transformation/seeds/forge_study_panel.csv` owns the accepted study membership.
Its only columns are unique `type_id` and manually assigned `study_category`.
Categories are presentation labels: Ships, Modules, Rigs, Drones, Ammunition and
probes, Structures, Deployables, and Minerals. They do not affect selection.

The selection window is 2022-06-01 through 2022-09-30 inclusive in The Forge:

- Include the eight conventional minerals (types 34–40 and 11399).
- From published types explicitly classified as Tech I (`meta_group_id = 1`) and
  evidenced as manufacturing products, take the top 50 by summed history order count.
- Separately require summed history order count to be at least the inclusive number
  of selection days (122 here), then take the top 50 by summed daily VWAP × volume.
  This is a total-activity requirement, not a requirement to trade on every day.
- Union and deduplicate. Rank by each metric alone; cutoff ties need owner review.

The original selection used a reference extract later than the market window as
manufacturing evidence. That does not establish that its classifications or recipes
held in 2022. The notebook retained ranks and totals as review outputs and wrote
the two-column seed from selected IDs and manual categories.
The initial accepted seed has 103 types; count is an outcome, not a selection target.

`int_study_panel` resolves current authoritative names without filtering selected IDs.
`int_study_panel_history` exposes observed Forge rows from 2022-06-01 through the
available cutoff, preserving source values. Both are local scratch analytical models,
not new durable publications. They add no calendar filling or introduction-date inference.
The minerals are a declared study component, not the complete Tech I input universe.

Curated datasets standardize naming, grain, and derivations for analytics and ML.

### `curated_daily_prices`

Current implemented curated price mart for BI publication.

Contract highlights:

- grain is one row per `(market_date, region_id, type_id)`
- `vwap_price` carries forward ESI `average` semantics as VWAP
- `intraday_price_spread` is derived as `highest - lowest`
- `intraday_volatility_ratio` is derived as `(highest - lowest) / vwap_price` when
  `vwap_price > 0`
- published contract lives at `../datasets/contracts/curated_daily_prices.md`

### `curated_trade_volume`

Current implemented curated trade-volume mart for BI publication.

Contract highlights:

- grain is one row per `(market_date, region_id, type_id)`
- `traded_units` carries forward staged daily volume
- `total_isk_traded` is derived as `volume * average` in upstream `fact_market_history`
- `average_isk_per_order` is derived as `total_isk_traded / order_count` when
  `order_count > 0`, else `0`
- published contract lives at `../datasets/contracts/curated_trade_volume.md`

See [Data Lifecycle](data_lifecycle.md) for publication behavior and
[Storage Layout](storage_layout.md) for durable files and reader assumptions.
