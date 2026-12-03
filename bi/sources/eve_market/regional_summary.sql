with cutoff as (
  select max(market_date) - interval 89 day as start_date
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}')
),

regional_90d as (
  select
    v.region_id,
    sum(v.total_isk_traded) as total_isk_traded_90d,
    sum(v.traded_units) as traded_units_90d,
    sum(v.order_count) as order_count_90d,
    count(distinct v.type_id) as active_items_90d
  from read_parquet('${CURATED_TRADE_VOLUME_PARQUET}') as v
  cross join cutoff as c
  where v.market_date >= c.start_date
  group by v.region_id
),

grand_total as (
  select sum(total_isk_traded_90d) as all_isk_90d
  from regional_90d
),

regions as (
  select
    region_id,
    name_en as region_name
  from read_parquet('${REF_REGIONS_PARQUET}')
)

select
  r90.region_id,
  coalesce(reg.region_name, cast(r90.region_id as varchar)) as region_name,
  r90.total_isk_traded_90d,
  r90.total_isk_traded_90d / nullif(gt.all_isk_90d, 0) as isk_share_90d,
  r90.traded_units_90d,
  r90.order_count_90d,
  r90.active_items_90d
from regional_90d as r90
cross join grand_total as gt
left join regions as reg
  on r90.region_id = reg.region_id
order by r90.total_isk_traded_90d desc
