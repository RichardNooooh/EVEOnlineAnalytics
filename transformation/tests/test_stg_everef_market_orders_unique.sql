with duplicates as (
  select
    snapshot_ts,
    order_id,
    count(*) as row_count
  from {{ ref("stg_everef_market_orders") }}
  group by snapshot_ts, order_id
  having row_count > 1
)

select * from duplicates
