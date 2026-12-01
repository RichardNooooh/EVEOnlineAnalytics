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
- Route canonical S3 writes through one Airflow deployment using the 2-slot
  `canonical_market_writer` pool (`EVE_MARKET_WRITER_POOL`, `slots=2`).
  Market-history and reference ingestion write disjoint prefixes and each
  acquire `pool_slots=1` (so they can run in parallel), while mart builds
  acquire `pool_slots=2` so ingestion and manual backfills never overlap with a
  mart build.
- Failed selected input refreshes, builds, tests, or uploads leave `latest` unchanged.
- Respect ESI rate limits and `Expires` headers in scheduled ingestion.

## Run Scope

- Daily (`daily_market_refresh`, default `0 14 * * *` UTC): run
  `refresh_market_history` (`pool_slots=1`, `retries=2`) and
  `sync_current_references` (`pool_slots=1`, `retries=2`) in parallel, then run
  `publish_market_marts` (`pool_slots=2`) only when both succeed.
- Manual: publish marts on demand (`publish_market_marts`, `pool_slots=2`),
  backfill market history (`backfill_market_history`, `pool_slots=1`), sync the
  newest dated reference archive (`sync_references`, `pool_slots=1`), and
  backfill reference history (`backfill_references`, `pool_slots=1`) inside
  `canonical_market_writer`. Keep Everef and Fuzzwork order ingestion
  (`backfill_market_orders`, `backfill_fuzzwork_orders`) separately runnable,
  unscheduled, and outside `canonical_market_writer`.

## Deployment Notes

- PostgreSQL stores Airflow metadata. Compose supplies its own instance.
- Keep deployment-specific settings outside the DAG definitions.
- Airflow logs may live on shared NFS.
