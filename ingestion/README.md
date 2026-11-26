# Ingestion

Source-specific Python jobs download Everef archives, retain compressed
originals, and publish typed Parquet. Airflow owns canonical S3 writes.
`--local` selects a filesystem data root with the same logical layout.

| Job | Trigger and scope |
|---|---|
| Market history | Daily check of all listed dates since June 1, 2022 against accepted counts. Fetch and replace only dates with no accepted file or an increased source count. Date-range backfills are available separately. |
| References | Full download of Everef `latest` every day. Backfill all available dated unified extracts beginning April 29, 2023. Store each distinct compressed payload once; publish typed manufacturing and publication-status history. |
| Everef and Fuzzwork order snapshots | Manual only. Preserve distinct snapshots and make replay of the same snapshot idempotent. |

The first S3 backfill can reuse compressed Everef market files already on disk.
Choose one original per date and place it in the source archive area. Ingestion
still validates it and produces the typed file and accepted count. Existing
database rows are not needed for seeding. A fresh local run can download directly
from Everef instead.

The [data lifecycle](../docs/data_lifecycle.md) specifies each validation and
replacement rule. The [storage layout](../docs/storage_layout.md) distinguishes
retained originals, accepted inputs, and staged outputs. Fetch details belong
in Airflow logs. See the [Compose runbook](../infra/local/README.md) for
end-to-end verification.
