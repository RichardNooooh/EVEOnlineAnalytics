with max_dates as (
  select
    max(market_date) as max_date,
    max(market_date) - interval 29 day as rank_start_date,
    max(market_date) - interval 364 day as series_start_date
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}')
),

top_200_forge as (
  select v.type_id
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}') as v
  cross join max_dates as d
  where
    v.region_id = 10000002
    and v.market_date >= d.rank_start_date
  group by v.type_id
  order by sum(v.total_isk_traded) desc
  limit 200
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
  p.market_date,
  p.type_id,
  coalesce(t.type_name, cast(p.type_id as varchar)) as type_name,
  coalesce(t.group_name, 'Unknown') as group_name,
  coalesce(t.category_name, 'Unknown') as category_name,
  p.vwap_price,
  p.lowest,
  p.highest,
  p.intraday_price_spread,
  p.intraday_volatility_ratio,
  v.traded_units,
  v.order_count,
  v.total_isk_traded,
  v.average_isk_per_order
from read_parquet('${CURATED_DAILY_PRICES_PARQUET}') as p
inner join read_parquet('${CURATED_TRADE_VOLUME_PARQUET}') as v
  on
    p.market_date = v.market_date
    and p.region_id = v.region_id
    and p.type_id = v.type_id
inner join top_200_forge as top
  on p.type_id = top.type_id
cross join max_dates as d
left join dim_types as t
  on p.type_id = t.type_id
where
  p.region_id = 10000002
  and p.market_date >= d.series_start_date
order by p.type_id, p.market_date
