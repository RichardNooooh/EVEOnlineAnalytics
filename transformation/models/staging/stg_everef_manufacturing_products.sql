with source as (
  select
    cast(manufacturing_hash as varchar) as manufacturing_hash,
    cast(blueprint_type_id as bigint) as blueprint_type_id,
    cast(activity as varchar) as activity,
    cast(product_type_id as bigint) as product_type_id,
    cast(quantity as bigint) as quantity
  from {{ source('everef', 'raw_manufacturing_products') }}
)

select
  manufacturing_hash,
  blueprint_type_id,
  activity,
  product_type_id,
  quantity
from source
