# AGENTS.md

Reference file for agents working in this repo. Read this first, then read the
nearest scoped `AGENTS.md` for the area you are touching.

For any notebook work, including planning, inspection, documentation research,
authoring, or execution, read `experiments/AGENTS.md` first, including before
using Jupyter MCP tools.

## Project Contract

**Name:** `eve-market-analytics`

**Purpose:** End-to-end data engineering and MLOps portfolio project for virtual
economy analytics. Present this as an economic analytics platform, not a gaming
project.

Emphasize economic modeling, anomaly detection, publication contracts, and pipeline
engineering.

## Hard Architecture Rules

- Published Parquet is canonical. Default to private S3; `--local` uses the same
  layout on the filesystem. Keep original source archives for replay.
- DuckDB is local or transient compute. Keep work databases on job-local scratch,
  never in shared writable storage.
- One Airflow deployment owns canonical S3 writes. Serialize market/reference
  ingestion and backfills with the mart build.
- Test both marts before changing `latest`, the single manifest that publishes
  the pair. Leave the previous pair visible on failure.
- PostgreSQL serves Airflow metadata, not analytical storage or ingestion state.

Primary architecture references: `docs/architecture.md`, `docs/data_lifecycle.md`,
`docs/storage_layout.md`, `docs/runtime_contract.md`, and ADR-013.

## Scoped Guides

- Documentation and ADRs: `docs/AGENTS.md`
- Dataset contracts, schemas, reference data, manifests: `datasets/AGENTS.md`
- Ingestion sources, clients, pipelines, publishers: `ingestion/AGENTS.md`
- dbt transforms and SQL models: `transformation/AGENTS.md`
- Airflow DAGs and orchestration: `orchestration/AGENTS.md`
- Local analytics demo harness notes: `infra/local/README.md`
- Experiments and validation evidence: `experiments/AGENTS.md`

## Tool Boundaries

Every tool has a distinct purpose. Do not add new tools without justification.

| Layer | Tool | Purpose |
|---|---|---|
| Extract + Publish | Python | Source-specific extraction, validation, and file publication |
| Storage | Parquet on S3 or filesystem | Canonical typed inputs and curated outputs; retain originals separately |
| Compute | DuckDB | Local dev queries, dbt work DBs, and single-writer batch compute only |
| Transform | dbt | SQL transformations, tests, and documentation |
| Orchestration | Airflow | DAG-based scheduling for ingestion, transforms, training, predictions, and monitoring |
| Cloud-readiness | Snowflake | Optional on-demand warehouse proof; not a pipeline dependency |
| BI | Evidence OSS | Static market analytics and case-study reporting from published outputs |
| Experiment Tracking | MLflow | Training runs, parameters, metrics, model registry |
| Model Serving | BentoML | REST API serving trained models |
| Model Monitoring | Evidently | Data drift, prediction drift, retraining triggers |
| Infra Monitoring | VictoriaMetrics + Grafana | Pipeline health, durations, API errors, resource usage |

Explicit non-goals: Airbyte, Great Expectations, DVC, PowerBI, and Tableau.

ESI ingestion is not implemented. The ingestion workload handles Everef archives.

## Global Conventions

- `mise` bootstraps non-Python runtime/toolchain entrypoints: Python and `uv`.
  `uv` manages Python-specific tooling, scoped Python project environments,
  locks, and Python CLI tools such as `ruff`, `ty`, `sqlfluff`, `dbt`, and
  `pytest`.
- Keep repo-wide Python tool configuration such as Ruff in the repo-root
  `pyproject.toml`. Keep package metadata, dependencies, scripts, pytest
  config, and locks in the scoped Python project that owns them, such as
  `ingestion/pyproject.toml` and `ingestion/uv.lock`, unless the repo is
  deliberately migrated to a root `uv` workspace.
- Do not directly modify `uv.lock` or `pyproject.toml` if a `uv` command can do it by itself.
  Example: Do not add a package directly to `pyproject.toml`; use `uv add {package}`.
- CI may pre-install Python CLI tools with `uv tool install` before invoking
  them through `uvx` to keep validation output clean.
- SQL uses lowercase keywords, CTEs over subqueries, one model per file, and prefixes
  such as `stg_`, `int_`, `fact_`, `dim_`, `mart_`, and `feat_`.
- OpenTofu uses standard HCL formatting with `tofu fmt`.
- Git uses conventional commits. Feature branches are off `master`; PRs are required.
- Commit titles and bodies use prefixes such as `docs:`, `cleanup:`, `feat:`,
  `refactor:`, or `fix:` followed by a capitalized action verb.
- Commit bodies should use one `{prefix}: {Verb}...` line per change, without
  `Co-Authored-By:` trailers.
- When faced with **any** architectural/design/coding decision, ask before proceeding instead
  of coming up with some half-baked solution.

## Common Task Routing

- Add a new data source: update ingestion, dataset contracts, data dictionary, and
  planned dbt staging sources.
- Add a new ML feature: update `transformation/models/ml_features/` contracts and related
  dataset/documentation.
- Write a dbt test: prefer schema YAML or `transformation/tests/` when the dbt project
  exists.
- Update storage architecture: start with `docs/architecture.md`,
  `docs/storage_layout.md`, and ADRs before implementation.
- Add a monitoring dashboard: document workload metrics here. Configure
  infrastructure monitoring in the deployment environment.
- Diagnose errors: identify likely fixes, then validate with local evidence or online
  references when useful.

## Agent skills

### Issue tracker

Issues are tracked in this repository's GitHub Issues. See `docs/agents/issue-tracker.md`.

### Domain docs

Domain documentation uses a single-context layout. See `docs/agents/domain.md`.
