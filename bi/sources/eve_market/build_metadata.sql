with prices as (
  select
    count(*) as total_rows,
    min(market_date) as min_market_date,
    max(market_date) as max_market_date,
    count(distinct market_date) as distinct_dates,
    count(distinct region_id) as region_count,
    count(distinct type_id) as item_count
  from read_parquet('${CURATED_DAILY_PRICES_PARQUET}')
),

volume as (
  select
    sum(total_isk_traded) as total_isk_traded,
    sum(traded_units) as total_traded_units,
    sum(order_count) as total_order_count
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}')
)

select
  '${BUILD_ID}' as build_id,
  '${BUILT_AT}' as built_at,
  p.min_market_date,
  p.max_market_date,
  p.distinct_dates,
  p.total_rows,
  p.region_count,
  p.item_count,
  v.total_isk_traded,
  v.total_traded_units,
  v.total_order_count
from prices as p
cross join volume as v
