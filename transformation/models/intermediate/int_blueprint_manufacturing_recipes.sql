with activities as (
  select
    manufacturing_hash,
    blueprint_type_id,
    activity,
    max_production_limit,
    manufacturing_time,
    material_count
  from {{ ref('stg_everef_manufacturing_activities') }}
  where activity = 'manufacturing'
),

products as (
  select
    manufacturing_hash,
    blueprint_type_id,
    activity,
    product_type_id,
    quantity as product_quantity
  from {{ ref('stg_everef_manufacturing_products') }}
  where activity = 'manufacturing'
),

materials as (
  select
    manufacturing_hash,
    blueprint_type_id,
    activity,
    material_type_id,
    quantity as material_quantity
  from {{ ref('stg_everef_manufacturing_materials') }}
  where activity = 'manufacturing'
)

select
  a.manufacturing_hash,
  a.blueprint_type_id,
  p.product_type_id,
  p.product_quantity,
  m.material_type_id,
  m.material_quantity,
  a.manufacturing_time,
  a.max_production_limit,
  a.material_count
from activities as a
inner join products as p
  on
    a.manufacturing_hash = p.manufacturing_hash
    and a.blueprint_type_id = p.blueprint_type_id
    and a.activity = p.activity
inner join materials as m
  on
    a.manufacturing_hash = m.manufacturing_hash
    and a.blueprint_type_id = m.blueprint_type_id
    and a.activity = m.activity
