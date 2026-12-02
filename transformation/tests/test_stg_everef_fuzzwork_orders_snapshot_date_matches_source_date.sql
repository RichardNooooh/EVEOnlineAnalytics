select *
from {{ ref('stg_everef_fuzzwork_orders') }}
where cast(snapshot_ts as date) not in (source_date, source_date - interval 1 day)
