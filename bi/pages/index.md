---
title: EVE Market Overview
---

```sql meta
select
  build_id,
  built_at,
  min_market_date,
  max_market_date,
  distinct_dates,
  total_rows,
  region_count,
  item_count,
  total_isk_traded,
  total_traded_units,
  total_order_count
from eve_market.build_metadata
```

```sql recent_daily
select
  market_date,
  total_isk_traded / 1e12 as total_isk_trillions,
  traded_units,
  order_count,
  active_items,
  active_regions,
  median_intraday_volatility_ratio
from eve_market.market_overview_daily
order by market_date
```

```sql top_regions
select
  region_name,
  total_isk_traded_90d / 1e12 as total_isk_trillions_90d,
  isk_share_90d,
  order_count_90d,
  active_items_90d
from eve_market.regional_summary
order by total_isk_traded_90d desc
limit 15
```

# EVE Market Overview

Daily regional market prices and trade volume from published Parquet marts (`curated_daily_prices` and `curated_trade_volume`), resolved atomically through `latest.json`.

<BigValue data={meta} value=distinct_dates title="Accepted Market Days" fmt="num0" />
<BigValue data={meta} value=total_rows title="Curated Mart Rows" fmt="num0" />
<BigValue data={meta} value=item_count title="Distinct Items" fmt="num0" />
<BigValue data={meta} value=region_count title="Regions" fmt="num0" />

## Macro Traded Value (Full History)

<AreaChart
  data={recent_daily}
  x=market_date
  y=total_isk_trillions
  title="Daily Universe ISK Traded (Trillions ISK)"
  yAxisTitle="Trillions ISK"
  xFmt="yyyy-mm-dd"
/>

## Daily Order Activity (Full History)

<BarChart
  data={recent_daily}
  x=market_date
  y=order_count
  title="Daily Historical Order Count"
  yAxisTitle="Orders"
  xFmt="yyyy-mm-dd"
/>

## Regional Concentration (Last 90 Days)

<BarChart
  data={top_regions}
  x=region_name
  y=total_isk_trillions_90d
  swapXY=true
  title="Top 15 Regions by Traded Value (Trillions ISK)"
  yAxisTitle="Trillions ISK"
/>

<DataTable data={top_regions} rows=15>
  <Column id=region_name title="Region" />
  <Column id=total_isk_trillions_90d title="90d ISK (T)" fmt="num2" />
  <Column id=isk_share_90d title="Universe Share" fmt="pct1" />
  <Column id=order_count_90d title="90d Orders" fmt="num0" />
  <Column id=active_items_90d title="Active Items" fmt="num0" />
</DataTable>

## Publication Metadata

<DataTable data={meta} rows=1>
  <Column id=build_id title="Build ID" />
  <Column id=min_market_date title="First Date" />
  <Column id=max_market_date title="Latest Date" />
  <Column id=built_at title="Published (UTC)" />
</DataTable>

## Explore

- [Daily Prices & Volatility](/prices)
- [Trade Volume & Liquidity](/volume)
