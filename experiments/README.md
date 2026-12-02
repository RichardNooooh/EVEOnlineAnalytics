# Experiments

Exploratory notebooks provide supporting evidence for analytical decisions. Durable
transformations belong in dbt after an experiment establishes a stable rule.

## Detection Performance Evidence

[`pelt-library-benchmark/`](pelt-library-benchmark/README.md) contains the
sktime/skchange L1/L2 benchmark runner and retained timing/parity evidence.
Replay the frozen sample without a database. New runs use the shared experiments
environment and write outputs and caches under `experiments/.local/`.

## EVE Ref Studies

Source exploration, ingestion prototypes, and archive-behavior studies live in
`everef/`. Notebook names describe their subject; they are not a chronological
sequence.

| Notebook | Purpose |
|---|---|
| [Endpoint exploration](everef/endpoint-exploration.ipynb) | Explore source datasets, schemas, and reference-data relationships. |
| [Market-history ingestion prototype](everef/market-history-dlt.ipynb) | Records an early experiment in source extraction and publication. |
| [In-place archive updates](everef/market-history-inplace-update-exploration.ipynb) | Inspect archive metadata and publication behavior. |
| [Market-history revisions](everef/market_history_revisions/analysis.ipynb) | Compare retained archive snapshots and totals; see the [study files and watcher instructions](everef/market_history_revisions/README.md). |

Use the shared experiments environment for these notebooks. Run them from the
repository root or any directory under `experiments/`; local paths are resolved
from the repository root. Cached source files and revision evidence remain under
`experiments/.local/`.

## Notebook Setup

New notebooks default to marimo and use the shared experiments environment.
From the repository root, sync dependencies and open a notebook:

```bash
uv sync --project experiments
mise run marimo:edit -- experiments/path/to/notebook.py
```

The `marimo:edit` task enables `--watch` to synchronize external saves from Neovim
with the session. Under
the default manual execution behavior, affected dependent cells become stale and
can be run when needed. Agents editing a live session use the `marimo-pair` workflow.

Existing `.ipynb` notebooks can be opened in JupyterLab or VS Code. New data
exploration uses published Parquet with local DuckDB. See
[Parquet inspection](../transformation/README.md#inspect-published-parquet).
Use native marimo SQL cells for exploration and notebook inputs, keeping
dataframes in Polars.

### Interactive Study Notebooks

All `market_analysis/` notebooks run in **Marimo** against published Parquet via
[`market_analysis/parquet_access.py`](market_analysis/parquet_access.py) (reading
`curated/market-marts/latest.json`, `curated/analysis-marts/latest.json`, and
`typed/everef/reference-data/latest.json` into in-memory DuckDB views):

- [01: EDA and study panel selection](market_analysis/01_eda_and_study_panel_selection.py):
  Forge activity rankings, source-row coverage, retained 99-item panel
  distributions, production graph, and reproducible seed exports.
- [03: Weekly item peer network](market_analysis/03_item_peer_network.py):
  tracks which of the 99 panel items repeatedly move to the same side of their
  other peers’ median weekly change. Play or scrub the timeline to follow links
  across weeks. Focus an item to see which neighbors it gained, lost, or
  retained; the timeline counts remain network-wide. Positions help track items
  and do not measure economic distance.
- [05: Detection method exploration](market_analysis/05_detection_method_exploration.py):
  Rolling MAD, Rolling Z-score, and retrospective PELT change-point exploration
  with native Marimo Signal Explorer and Full-data Explorer controls. Hover
  shows original scores and baseline diagnostics; color clipping does not change
  scores. Unscored observations remain distinct.

Run `mise run transform:export-analysis` after updating seeds or ingesting new
market/reference data so `curated/analysis-marts/latest.json` is up to date.
