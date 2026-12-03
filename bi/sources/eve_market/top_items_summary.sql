with cutoff as (
  select max(market_date) - interval 29 day as start_date
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}')
),

forge_volume_30d as (
  select
    v.type_id,
    max(v.market_date) as latest_date,
    sum(v.traded_units) as traded_units_30d,
    sum(v.order_count) as order_count_30d,
    sum(v.total_isk_traded) as total_isk_traded_30d,
    case
      when sum(v.order_count) > 0 then sum(v.total_isk_traded) / sum(v.order_count)
      else 0.0
    end as avg_isk_per_order_30d
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}') as v
  cross join cutoff as c
  where
    v.region_id = 10000002
    and v.market_date >= c.start_date
  group by v.type_id
),

forge_prices_30d as (
  select
    p.type_id,
    arg_max(p.vwap_price, p.market_date) as latest_vwap_price,
    avg(p.intraday_volatility_ratio) as avg_intraday_volatility_ratio_30d
  from read_parquet('${CURATED_DAILY_PRICES_PARQUET}') as p
  cross join cutoff as c
  where
    p.region_id = 10000002
    and p.market_date >= c.start_date
  group by p.type_id
),

dim_types as (
  select
    type_id,
    type_name,
    group_name,
    category_name
  from read_parquet('${DIM_TYPES_PARQUET}')
)

select
  v.type_id,
  coalesce(t.type_name, cast(v.type_id as varchar)) as type_name,
  coalesce(t.group_name, 'Unknown') as group_name,
  coalesce(t.category_name, 'Unknown') as category_name,
  v.latest_date,
  p.latest_vwap_price,
  p.avg_intraday_volatility_ratio_30d,
  v.total_isk_traded_30d,
  v.traded_units_30d,
  v.order_count_30d,
  v.avg_isk_per_order_30d
from forge_volume_30d as v
inner join forge_prices_30d as p
  on v.type_id = p.type_id
left join dim_types as t
  on v.type_id = t.type_id
order by v.total_isk_traded_30d desc
limit 200
