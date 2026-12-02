with source as (
  select
    cast(manufacturing_hash as varchar) as manufacturing_hash,
    cast(blueprint_type_id as bigint) as blueprint_type_id,
    cast(activity as varchar) as activity,
    cast(max_production_limit as bigint) as max_production_limit,
    cast(manufacturing_time as bigint) as manufacturing_time,
    cast(material_count as bigint) as material_count,
    cast(product_count as bigint) as product_count
  from {{ source('everef', 'raw_manufacturing_activities') }}
)

select
  manufacturing_hash,
  blueprint_type_id,
  activity,
  max_production_limit,
  manufacturing_time,
  material_count,
  product_count
from source
