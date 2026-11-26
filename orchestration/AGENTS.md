# orchestration/AGENTS.md

Read this when changing Airflow DAGs, orchestration includes, plugins, schedules, or
task dependencies.

## Read First

- `../AGENTS.md`
- `../ingestion/AGENTS.md` for ingestion DAGs
- `../transformation/AGENTS.md` for dbt DAGs
- `../docs/runtime_contract.md` for deployment and runtime requirements
- `../infra/local/README.md` for the local analytics harness

## Airflow Role

- Airflow schedules ingestion, transforms, training, predictions, and monitoring.
- Ingestion tasks run source-specific Python jobs.
- Transform tasks run dbt with local/transient DuckDB work databases only.
- Training and model jobs should use MLflow for experiment tracking when implemented.
- Monitoring jobs should use Evidently for data and prediction drift when implemented.

## Runtime Rules

- Do not mount shared RWX storage for writable DuckDB work databases.
- Route canonical S3 writes through one Airflow deployment. Serialize market and
  reference input changes with the mart build, including manual backfills.
- Failed selected input refreshes, builds, tests, or uploads leave `latest` unchanged.
- Respect ESI rate limits and `Expires` headers in scheduled ingestion.

## Run Scope

- Daily: refresh market history and references, then build and test both marts.
- Manual: backfill market history and references. Keep Everef and Fuzzwork order
  ingestion separately runnable and unscheduled.

## Deployment Notes

- PostgreSQL stores Airflow metadata. Compose supplies its own instance.
- Keep deployment-specific settings outside the DAG definitions.
- Airflow logs may live on shared NFS.
