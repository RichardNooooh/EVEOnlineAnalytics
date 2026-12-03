---
title: Daily Prices & Volatility
---

```sql item_options
select distinct
  type_name
from eve_market.top_items_daily
order by type_name
```

<Dropdown
  data={item_options}
  name=selected_item
  value=type_name
  title="Select Item (The Forge, Top 200 by 30d ISK)"
  defaultValue="PLEX"
/>

```sql selected_item_prices
select
  market_date,
  type_name,
  category_name,
  group_name,
  vwap_price,
  lowest,
  highest,
  intraday_price_spread,
  intraday_volatility_ratio
from eve_market.top_items_daily
where type_name = '${inputs.selected_item.value}'
order by market_date
```

```sql top_prices_table
select
  type_name,
  category_name,
  group_name,
  latest_vwap_price,
  avg_intraday_volatility_ratio_30d,
  total_isk_traded_30d / 1e9 as total_isk_billions_30d
from eve_market.top_items_summary
order by total_isk_traded_30d desc
limit 100
```

# Daily Prices & Volatility (The Forge)

Volume-weighted average price (VWAP) and daily high-low range metrics in The Forge (`region_id = 10000002`).

## {inputs.selected_item.value} — 365-Day VWAP & Intraday Range

<LineChart
  data={selected_item_prices}
  x=market_date
  y={['vwap_price', 'lowest', 'highest']}
  title="Daily VWAP, Low, and High (ISK)"
  yAxisTitle="ISK per Unit"
  xFmt="yyyy-mm-dd"
/>

<BarChart
  data={selected_item_prices}
  x=market_date
  y=intraday_volatility_ratio
  title="Intraday Volatility Ratio ((High - Low) / VWAP)"
  yAxisTitle="Ratio"
  xFmt="yyyy-mm-dd"
/>

## Top 100 Forge Items by 30-Day Traded Value

<DataTable data={top_prices_table} search=true rows=20>
  <Column id=type_name title="Item" />
  <Column id=category_name title="Category" />
  <Column id=group_name title="Group" />
  <Column id=latest_vwap_price title="Latest VWAP (ISK)" fmt="num2" />
  <Column id=avg_intraday_volatility_ratio_30d title="30d Avg Volatility" fmt="pct1" />
  <Column id=total_isk_billions_30d title="30d ISK (B)" fmt="num1" />
</DataTable>
