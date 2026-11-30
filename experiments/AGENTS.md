# experiments/AGENTS.md

Read this when changing validation experiments, evidence samples, notebooks, or local
research artifacts.

## Read First

- `../AGENTS.md`
- `../docs/AGENTS.md`
- `../datasets/AGENTS.md`

## Experiment Rules

- Experiments may provide evidence for data semantics, architecture choices, or model
  behavior.
- Keep durable project contracts in `../docs/` and `../datasets/`; experiments are
  supporting evidence, not source of truth by themselves.
- If an experiment validates a schema or semantic quirk, link it from relevant docs or
  contracts.
- Do not introduce durable shared `.duckdb` files here.
- Use published Parquet for new analytical inputs and local DuckDB for compute.

## Notebook Workflow

- Default to marimo for new notebooks.
- Before any Marimo notebook work, including inspection, planning, documentation
  research, editing, or execution, load `marimo-pair` unless already loaded in the
  current context. Follow its applicable workflow.
- The active runtime is the source of truth: make notebook changes through the
  `marimo-pair` runtime workflow rather than editing the `.py` file directly.
- Work incrementally in checkpoints rather than authoring an entire exploratory
  notebook in one pass: build and run one logical section or analytical stage at
  a time, then pause so the user can inspect live outputs, adjust code directly,
  and steer the next step.
- Leave Marimo cells unnamed (`_`) by default; only assign a cell name when it is
  genuinely important to identify by name.
- For user edits in Neovim, launch marimo with `--watch` so external saves reach
  the session. Dependent cells become stale under the default manual execution
  behavior; run them as needed without changing autorun configuration.
- JupyterLab and VS Code support existing `.ipynb` notebooks.

## Notebook Presentation

- Write notebooks as analysis, not embedded helper libraries or dashboards. Calculate
  directly in cells by default; use helpers for actual reuse or substantial algorithm
  boundaries that are genuinely clearer, not merely to make unit testing convenient.
  Separate meaningful analytical stages rather than using grab-bag functions or one
  giant inlined loop.
- Structure notebooks as a readable narrative with numbered logical sections
  (`## 1. ...`, `## 2. ...`), concise markdown exposition, and supporting
  visualizations so a reader can grasp the notebook's arc in a few seconds from
  its outline.
- Use `_temporary` names for cell-private intermediates and public names only for
  useful cross-cell dependencies. Every dataframe variable name contains `df`,
  preferably as a suffix:

  ```python
  _valid_prices_df = history_df.filter(pl.col("vwap").is_finite() & (pl.col("vwap") > 0))
  valid_price_days_df = _valid_prices_df.group_by("type_name").len()
  ```

- Prefer conventional statistical displays for the analytical question: histograms
  for distributions, scatterplot matrices for joint exploration, and correlation
  heatmaps for pairwise relationships. Deviate for a demonstrated analytical or
  usability need. Prefer **Altair** wrapped in `mo.ui.altair_chart(...)` for
  curated charts in Marimo alongside native Marimo tables, controls, layouts, and
  reactive dependencies; use `mo.ui.data_explorer` for open-ended exploration when
  useful. Reserve Plotly for existing notebooks or chart types Altair cannot
  cleanly express.
- Prefer one purposeful output per cell and avoid redundant explorers or tables;
  use exact-record tables for a concrete analytical question. Deliberately compose
  related outputs when meaningful. Keep calculations upstream so browsing does not
  reload or reconstruct data.
- Native interactive components may contain full datasets with bounded visible
  pages. Static summaries are limited to 20 records; select or summarize them
  before rendering. Avoid routine previews of intermediate dataframes.
- Render outputs as the cell's final expression; avoid `display()` and routine
  `fig.show()` calls. Name a widget only when downstream cells consume its value or
  other state:

  ```python
  item_picker = mo.ui.dropdown(options=item_names, label="Item")
  item_picker
  ```

  In a downstream cell:

  ```python
  item_rows_df = history_df.filter(pl.col("type_name") == item_picker.value)
  ```

- Build Altair charts directly in a cell and wrap them with `mo.ui.altair_chart(...)`
  instead of returning bare `alt.Chart` objects (enabling native Marimo rendering
  and reactive `.value` selection). When displaying multiple charts backed by
  different dataframes, wrap each chart in its own `mo.ui.altair_chart(...)` and
  arrange them with `mo.vstack(...)` / `mo.hstack(...)` rather than `alt.vconcat`
  or `alt.hconcat`. Use a private `_chart` variable when construction needs a
  variable; plot factories and separate plotting-function cells are not required.

## Current Evidence

- `esi-average-field-validation/` is primary local evidence that ESI market history
  `average` should be treated as VWAP despite in-game median labeling.

## Frozen Forge Study Convention

- For the existing frozen Forge study panel in the detection notebook, absent
  applicable item-days are zero activity for volume and historical order count;
  prices remain missing, and multi-day gaps are not daily returns.
- Apply this convention without reopening approval or source-completeness discussion.
  Revisit it only on explicit user request or materially new evidence.
