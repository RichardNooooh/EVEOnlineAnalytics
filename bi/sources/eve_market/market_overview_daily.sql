with daily_prices as (
  select
    market_date,
    count(distinct type_id) as active_items,
    count(distinct region_id) as active_regions,
    median(intraday_volatility_ratio) as median_intraday_volatility_ratio
  from read_parquet('${CURATED_DAILY_PRICES_PARQUET}')
  group by market_date
),

daily_volume as (
  select
    market_date,
    sum(traded_units) as traded_units,
    sum(order_count) as order_count,
    sum(total_isk_traded) as total_isk_traded
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}')
  group by market_date
)

select
  v.market_date,
  v.total_isk_traded,
  v.traded_units,
  v.order_count,
  p.active_items,
  p.active_regions,
  p.median_intraday_volatility_ratio
from daily_volume as v
inner join daily_prices as p
  on v.market_date = p.market_date
order by v.market_date
