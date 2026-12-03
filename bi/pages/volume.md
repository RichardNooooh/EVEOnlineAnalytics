---
title: Trade Volume & Liquidity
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
  defaultValue="Tritanium"
/>

```sql selected_item_volume
select
  market_date,
  type_name,
  traded_units,
  order_count,
  total_isk_traded / 1e9 as total_isk_billions,
  average_isk_per_order / 1e6 as avg_isk_per_order_millions
from eve_market.top_items_daily
where type_name = '${inputs.selected_item.value}'
order by market_date
```

```sql top_volume_table
select
  type_name,
  category_name,
  group_name,
  total_isk_traded_30d / 1e9 as total_isk_billions_30d,
  traded_units_30d,
  order_count_30d,
  avg_isk_per_order_30d / 1e6 as avg_isk_per_order_millions_30d
from eve_market.top_items_summary
order by total_isk_traded_30d desc
limit 100
```

# Trade Volume & Liquidity (The Forge)

Daily traded ISK value, unit turnover, and historical order counts in The Forge (`region_id = 10000002`).

## {inputs.selected_item.value} — 365-Day Turnover & Order Activity

<BarChart
  data={selected_item_volume}
  x=market_date
  y=total_isk_billions
  title="Daily Traded Value (Billions ISK)"
  yAxisTitle="Billions ISK"
  xFmt="yyyy-mm-dd"
/>

<LineChart
  data={selected_item_volume}
  x=market_date
  y=order_count
  title="Daily Historical Order Count"
  yAxisTitle="Orders"
  xFmt="yyyy-mm-dd"
/>

## Top 100 Forge Items by 30-Day Turnover

<DataTable data={top_volume_table} search=true rows=20>
  <Column id=type_name title="Item" />
  <Column id=category_name title="Category" />
  <Column id=group_name title="Group" />
  <Column id=total_isk_billions_30d title="30d ISK (B)" fmt="num1" />
  <Column id=traded_units_30d title="30d Units" fmt="num0" />
  <Column id=order_count_30d title="30d Orders" fmt="num0" />
  <Column id=avg_isk_per_order_millions_30d title="Avg ISK/Order (M)" fmt="num2" />
</DataTable>
