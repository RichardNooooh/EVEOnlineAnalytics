---
status: accepted
date: 2026-03-26
tags:
  - tools
amended:
  - 2026-04-10
  - 2026-04-13
  - 2026-04-14
  - 2026-05-10
  - 2026-05-12
  - 2026-05-22
  - 2026-06-11
  - 2026-11-26
---

# ADR-003 - Tools Used and Not Used

## Context

Every tool in the stack must have a distinct, non-overlapping purpose and a
one-sentence justification for its inclusion over alternatives. Deliberate exclusions
and the reasoning behind them are themselves part of the architecture record.

This ADR is the canonical taxonomy for the stack.

This ADR records analytics workload tools. The
[runtime contract](../runtime_contract.md) specifies what a deployment must
provide without prescribing how its infrastructure is provisioned.

## Decision

The stack is defined by the two tables below.

### Selected tools

| Layer | Tool | Justification |
|---|---|---|
| **Orchestration** | Airflow | Industry-standard DAG orchestrator for ingestion, dbt, and ML jobs. |
| **Ingestion** | Python | Source-specific download, validation, and file publication for Everef archives. See ADR-005 and ADR-013. |
| **Storage** | Parquet on S3 or the local filesystem | Canonical typed inputs and published marts, with compressed source originals retained separately for replay. See ADR-013. |
| **Compute** | DuckDB (local or transient only) | Embedded analytical engine for queries and batch jobs. Work databases belong on scratch. |
| **Transformation** | dbt | Builds and tests marts in scratch DuckDB before the publisher exposes both Parquet outputs. |
| **BI** | Evidence OSS | Static BI and case-study site built from Markdown, SQL, and published analytical outputs. |
| **ML Experiment Tracking** | MLflow | Tracks experiments, parameters, metrics, and model artifacts; integrates cleanly with Python training scripts and serves as the model registry. |
| **ML Serving** | BentoML | Packages trained models as REST APIs with health checks and rolling restarts. |
| **Model Monitoring** | Evidently | Generates data drift and model performance reports as part of the analytics workload. |
| **Cloud Proof - Managed Warehouse** | Snowflake (optional, on demand) | A separate portfolio exercise, not an ingestion or publication dependency. |
| **Runtime Bootstrap** | mise | Bootstraps non-Python runtime/toolchain entrypoints: Python and `uv`. |
| **Python Project & Tool Management** | uv | Manages scoped Python environments, lockfiles, and Python CLI tools such as `ruff`, `ty`, `sqlfluff`, `dbt`, and `pytest`. |
| **Local Validation** | pre-commit | Runs repo-scoped validation before commit. |
| **CI/CD** | GitHub Actions + GHCR | Runs validation workflows and publishes trusted ingestion container images. |

### Tools explicitly not used

| Tool | Reason for Exclusion |
|---|---|
| **Airbyte** | Removed after evaluation. The project has two well-defined source types, does not need Airbyte's platform overhead, and is moving toward explicit single-writer dataset publication rather than syncs into a mutable destination warehouse. See ADR-004 and ADR-005. |
| **Great Expectations** | Overlaps with dbt tests. dbt tests cover schema, business logic, freshness, and custom assertions sufficiently for this project's scope. |
| **DVC** | Retained source archives, published Parquet, and the mart manifest meet the workload's storage needs. A second versioning system is not needed. |
| **dlt** | Everef uses explicit Python ingestion. The Parquet publisher does not need a generic extraction or loading framework. |
| **Tableau** | Evidence OSS is the sole BI and case-study publishing surface. Tableau would duplicate the reporting layer and split effort across two presentation stacks. |
| **PowerBI** | Evidence OSS is the sole BI and case-study publishing surface. Adding PowerBI provides no incremental portfolio value and splits effort. |

## Amendments

- 2026-04-10 - Airbyte formally moved to "not used"
  - Airbyte was included in the original stack as the EL tool and appeared in the
    "Tools in use" table. Following the evaluation documented in ADR-004, Airbyte
    was removed from the stack entirely and moved to the "Tools explicitly not
    used" table. The original inclusion is preserved in git history.

- 2026-04-13 - Storage and compute were separated
  - The earlier taxonomy implicitly treated DuckDB as both storage and compute.
    Following ADR-007, the stack now distinguishes shared storage from local or
    transient compute. This was later refined by ADR-008 so DuckLake tables are the
    canonical analytical table contract and Parquet is the physical file format.
    DuckDB remains in the stack as a local analytical engine only.

- 2026-04-14 - Validation tooling was documented explicitly
  - `pre-commit` is part of the documented local validation path.
  - GitHub Actions and GHCR are recorded as the CI and image-publishing path.

- 2026-05-10 - Refine storage contract for DuckLake
  - ADR-008 adopts DuckLake as the canonical analytical table format. Parquet remains
    the physical data file format rather than the table contract.

- 2026-05-12 - Split image publishing from self-hosted validation runners
  - The ingestion image workflow uses GitHub-hosted `ubuntu-latest` runners and publishes
    trusted `master` builds to GHCR.

- 2026-05-22 - Replace Tableau with Evidence OSS for BI delivery
  - The BI layer now uses Evidence OSS instead of Tableau.
  - Static site generation from markdown, SQL, and exported analytical outputs better fits
    the repo's code-first portfolio positioning and self-hosted publishing model.

- 2026-05-22 - Limit the tool taxonomy to the analytics workload
  - Removed deployment tooling from the taxonomy.

- 2026-06-11 - Clarified mise/uv tool management boundary
  - The earlier taxonomy described `mise` as the tool version manager for all
    CLI tools including Python, dbt, and Ruff.
  - `mise` now bootstraps only non-Python runtime/toolchain entrypoints:
    Python and `uv`.
  - `uv` owns Python-specific tool management: scoped project environments,
    lockfiles, and Python CLI tools (`ruff`, `ty`, `sqlfluff`, `dbt`, `pytest`).
  - CI may pre-install Python CLI tools with `uv tool install` before invoking
    them through `uvx` for clean validation output.

- 2026-11-26 - Adopt S3-first Parquet
  - [ADR-013](adr-013-s3-first-parquet-publication.md) replaces the analytical
    catalog and acquisition ledger with file publication.
