with source as (
  select
    cast(archive_date as date) as archive_date,
    cast(extract_hash as varchar) as extract_hash,
    cast(source_build_time as timestamp) as source_build_time,
    cast(time_basis as varchar) as time_basis,
    cast(is_complete as boolean) as is_complete,
    cast(manufacturing_hash as varchar) as manufacturing_hash,
    cast(type_publication_hash as varchar) as type_publication_hash,
    cast(group_publication_hash as varchar) as group_publication_hash
  from {{ source('everef', 'raw_reference_extracts') }}
)

select
  archive_date,
  extract_hash,
  source_build_time,
  time_basis,
  is_complete,
  manufacturing_hash,
  type_publication_hash,
  group_publication_hash
from source
