with dated_states as (
  select
    archive_date,
    manufacturing_hash,
    lag(manufacturing_hash) over (order by archive_date) as prev_manufacturing_hash
  from {{ ref('stg_everef_ref_extracts') }}
  where manufacturing_hash is not null
),

flagged_changes as (
  select
    archive_date,
    manufacturing_hash,
    case
      when prev_manufacturing_hash is null or manufacturing_hash != prev_manufacturing_hash then 1
      else 0
    end as is_new_span
  from dated_states
),

numbered_spans as (
  select
    archive_date,
    manufacturing_hash,
    sum(is_new_span) over (
      order by archive_date
      rows between unbounded preceding and current row
    ) as span_id
  from flagged_changes
),

collapsed_spans as (
  select
    span_id,
    manufacturing_hash,
    min(archive_date) as valid_from_date,
    max(archive_date) as last_observed_archive_date,
    count(*) as extract_count
  from numbered_spans
  group by span_id, manufacturing_hash
),

with_next_span as (
  select
    span_id,
    manufacturing_hash,
    valid_from_date,
    last_observed_archive_date,
    extract_count,
    lead(valid_from_date) over (order by valid_from_date) as next_valid_from_date
  from collapsed_spans
)

select
  span_id,
  manufacturing_hash,
  valid_from_date,
  last_observed_archive_date,
  extract_count,
  case
    when next_valid_from_date is not null then next_valid_from_date - 1
  end as valid_to_date
from with_next_span
