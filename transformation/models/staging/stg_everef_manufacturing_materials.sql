with source as (
  select
    cast(manufacturing_hash as varchar) as manufacturing_hash,
    cast(blueprint_type_id as bigint) as blueprint_type_id,
    cast(activity as varchar) as activity,
    cast(material_type_id as bigint) as material_type_id,
    cast(quantity as bigint) as quantity
  from {{ source('everef', 'raw_manufacturing_materials') }}
)

select
  manufacturing_hash,
  blueprint_type_id,
  activity,
  material_type_id,
  quantity
from source
