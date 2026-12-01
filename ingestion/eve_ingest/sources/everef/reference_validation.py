from __future__ import annotations

import hashlib
import json
import logging
import lzma
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import pyarrow as pa
import pyarrow.parquet as pq

if TYPE_CHECKING:
    from collections.abc import Collection

logger = logging.getLogger(__name__)

DIMENSION_NAMES: tuple[str, ...] = (
    "types",
    "regions",
    "groups",
    "categories",
    "market_groups",
    "meta_groups",
)

DIMENSION_MEMBER_MAP: dict[str, str] = {
    "types.json": "types",
    "regions.json": "regions",
    "groups.json": "groups",
    "categories.json": "categories",
    "market_groups.json": "market_groups",
    "meta_groups.json": "meta_groups",
}

REQUIRED_COMPLETE_MEMBERS: frozenset[str] = frozenset(
    {
        "types.json",
        "regions.json",
        "groups.json",
        "categories.json",
        "market_groups.json",
        "meta_groups.json",
        "blueprints.json",
    }
)

TYPES_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("type_id", pa.int64(), nullable=False),
        pa.field("name_en", pa.string(), nullable=True),
        pa.field("description_en", pa.string(), nullable=True),
        pa.field("group_id", pa.int64(), nullable=True),
        pa.field("category_id", pa.int64(), nullable=True),
        pa.field("market_group_id", pa.int64(), nullable=True),
        pa.field("published", pa.bool_(), nullable=False),
        pa.field("volume", pa.float64(), nullable=True),
        pa.field("icon_id", pa.int64(), nullable=True),
        pa.field("meta_group_id", pa.int64(), nullable=True),
    ]
)

REGIONS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("region_id", pa.int64(), nullable=False),
        pa.field("name_en", pa.string(), nullable=True),
        pa.field("description_en", pa.string(), nullable=True),
        pa.field("universe_id", pa.string(), nullable=True),
        pa.field("faction_id", pa.int64(), nullable=True),
        pa.field("wormhole_class_id", pa.int64(), nullable=True),
    ]
)

GROUPS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("group_id", pa.int64(), nullable=False),
        pa.field("name_en", pa.string(), nullable=True),
        pa.field("category_id", pa.int64(), nullable=True),
        pa.field("published", pa.bool_(), nullable=False),
        pa.field("icon_id", pa.int64(), nullable=True),
    ]
)

CATEGORIES_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("category_id", pa.int64(), nullable=False),
        pa.field("name_en", pa.string(), nullable=True),
        pa.field("published", pa.bool_(), nullable=False),
        pa.field("icon_id", pa.int64(), nullable=True),
    ]
)

MARKET_GROUPS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("market_group_id", pa.int64(), nullable=False),
        pa.field("name_en", pa.string(), nullable=True),
        pa.field("description_en", pa.string(), nullable=True),
        pa.field("parent_group_id", pa.int64(), nullable=True),
        pa.field("has_types", pa.bool_(), nullable=True),
        pa.field("icon_id", pa.int64(), nullable=True),
    ]
)

META_GROUPS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("meta_group_id", pa.int64(), nullable=False),
        pa.field("name_en", pa.string(), nullable=True),
        pa.field("description_en", pa.string(), nullable=True),
        pa.field("icon_id", pa.int64(), nullable=True),
    ]
)

DIMENSION_SCHEMAS: dict[str, pa.Schema] = {
    "types": TYPES_SCHEMA,
    "regions": REGIONS_SCHEMA,
    "groups": GROUPS_SCHEMA,
    "categories": CATEGORIES_SCHEMA,
    "market_groups": MARKET_GROUPS_SCHEMA,
    "meta_groups": META_GROUPS_SCHEMA,
}

MANUFACTURING_ACTIVITIES_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("blueprint_type_id", pa.int64(), nullable=False),
        pa.field("activity", pa.string(), nullable=False),
        pa.field("max_production_limit", pa.int64(), nullable=True),
        pa.field("manufacturing_time", pa.int64(), nullable=True),
        pa.field("material_count", pa.int64(), nullable=False),
        pa.field("product_count", pa.int64(), nullable=False),
    ]
)

MANUFACTURING_MATERIALS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("blueprint_type_id", pa.int64(), nullable=False),
        pa.field("activity", pa.string(), nullable=False),
        pa.field("material_type_id", pa.int64(), nullable=False),
        pa.field("quantity", pa.int64(), nullable=False),
    ]
)

MANUFACTURING_PRODUCTS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("blueprint_type_id", pa.int64(), nullable=False),
        pa.field("activity", pa.string(), nullable=False),
        pa.field("product_type_id", pa.int64(), nullable=False),
        pa.field("quantity", pa.int64(), nullable=False),
    ]
)

TYPE_PUBLICATION_STATUS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("type_id", pa.int64(), nullable=False),
        pa.field("group_id", pa.int64(), nullable=True),
        pa.field("published", pa.bool_(), nullable=False),
    ]
)

GROUP_PUBLICATION_STATUS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("group_id", pa.int64(), nullable=False),
        pa.field("published", pa.bool_(), nullable=False),
    ]
)

REFERENCE_EXTRACTS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("archive_date", pa.date32(), nullable=False),
        pa.field("extract_hash", pa.string(), nullable=False),
        pa.field("source_build_time", pa.timestamp("us", tz="UTC"), nullable=True),
        pa.field("time_basis", pa.string(), nullable=False),
        pa.field("is_complete", pa.bool_(), nullable=False),
        pa.field("manufacturing_hash", pa.string(), nullable=True),
        pa.field("type_publication_hash", pa.string(), nullable=True),
        pa.field("group_publication_hash", pa.string(), nullable=True),
    ]
)


class ReferenceArchiveValidationError(ValueError):
    """Raised when an Everef reference-data archive fails integrity, metadata, or schema checks."""


@dataclass(frozen=True)
class ManufacturingProjection:
    manufacturing_hash: str
    activities: pa.Table
    materials: pa.Table
    products: pa.Table


@dataclass(frozen=True)
class ProjectedReferenceExtract:
    dimensions: dict[str, pa.Table] | None
    manufacturing: ManufacturingProjection | None
    type_publication_status: pa.Table | None
    type_publication_hash: str | None
    group_publication_status: pa.Table | None
    group_publication_hash: str | None
    is_complete: bool
    missing_members: tuple[str, ...]
    empty_members: tuple[str, ...]
    filtered_type_stub_count: int


def _normalize_member_name(raw_name: str) -> str:
    posix = PurePosixPath(raw_name).as_posix()
    while posix.startswith("./"):
        posix = posix[2:]
    return posix.lstrip("/")


def _canonical_sha256(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _english_text(value: Any, *, field_label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        text = value.get("en")
        if text is None:
            return None
        if not isinstance(text, str):
            raise ReferenceArchiveValidationError(f"{field_label}.en must be a string, got {type(text).__name__}")
        return text
    if isinstance(value, str):
        return value
    raise ReferenceArchiveValidationError(f"{field_label} must be a string or dict, got {type(value).__name__}")


def _require_int(value: Any, *, field_label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReferenceArchiveValidationError(f"{field_label} must be an integer, got {value!r}")
    return value


def _optional_int(value: Any, *, field_label: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, field_label=field_label)


def _optional_float(value: Any, *, field_label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReferenceArchiveValidationError(f"{field_label} must be a number, got {value!r}")
    return float(value)


def _require_bool(value: Any, *, field_label: str) -> bool:
    if not isinstance(value, bool):
        raise ReferenceArchiveValidationError(f"{field_label} must be a boolean, got {value!r}")
    return value


def _optional_bool(value: Any, *, field_label: str) -> bool | None:
    if value is None:
        return None
    return _require_bool(value, field_label=field_label)


def _optional_str(value: Any, *, field_label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, (bool, dict, list)):
        raise ReferenceArchiveValidationError(f"{field_label} must be a scalar string, got {type(value).__name__}")
    return str(value)


def _is_hoboleaks_type_stub(rec: dict[str, Any]) -> bool:
    """Detect unreleased Hoboleaks stub records (e.g. {'type_materials': ...}) lacking type_id/name/published."""
    return rec.get("type_id") is None and rec.get("name") is None and rec.get("published") is None


def _table_from_columns(schema: pa.Schema, columns: dict[str, list[Any]]) -> pa.Table:
    arrays = [pa.array(columns[field.name], type=field.type) for field in schema]
    return pa.Table.from_arrays(arrays, schema=schema)


def _parse_json_object(raw_bytes: bytes, *, member_name: str, archive_name: str) -> dict[str, Any]:
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReferenceArchiveValidationError(f"Malformed {member_name} in {archive_name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReferenceArchiveValidationError(
            f"{member_name} in {archive_name} must be a JSON object, got {type(payload).__name__}"
        )
    return payload


def _project_types(
    payload: dict[str, Any],
    *,
    build_dimension: bool,
) -> tuple[pa.Table | None, pa.Table, str, int, int]:
    """Validate and project types.json into optional full dimension table + type_publication_status."""
    seen_ids: set[int] = set()
    dim_rows: list[
        tuple[
            int, str | None, str | None, int | None, int | None, int | None, bool, float | None, int | None, int | None
        ]
    ] = []
    pub_rows: list[tuple[int, int | None, bool]] = []
    stub_count = 0

    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"types.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        if _is_hoboleaks_type_stub(rec):
            stub_count += 1
            continue

        type_id = _require_int(rec.get("type_id"), field_label=f"types.json[{key}].type_id")
        if type_id in seen_ids:
            raise ReferenceArchiveValidationError(f"types.json has duplicate type_id={type_id}")
        seen_ids.add(type_id)

        group_id = _optional_int(rec.get("group_id"), field_label=f"types.json[{key}].group_id")
        published = _require_bool(rec.get("published"), field_label=f"types.json[{key}].published")
        pub_rows.append((type_id, group_id, published))

        if build_dimension:
            dim_rows.append(
                (
                    type_id,
                    _english_text(rec.get("name"), field_label=f"types.json[{key}].name"),
                    _english_text(rec.get("description"), field_label=f"types.json[{key}].description"),
                    group_id,
                    _optional_int(rec.get("category_id"), field_label=f"types.json[{key}].category_id"),
                    _optional_int(rec.get("market_group_id"), field_label=f"types.json[{key}].market_group_id"),
                    published,
                    _optional_float(rec.get("volume"), field_label=f"types.json[{key}].volume"),
                    _optional_int(rec.get("icon_id"), field_label=f"types.json[{key}].icon_id"),
                    _optional_int(rec.get("meta_group_id"), field_label=f"types.json[{key}].meta_group_id"),
                )
            )

    pub_rows.sort(key=lambda row: row[0])
    type_pub_hash = _canonical_sha256([[row[0], row[1], row[2]] for row in pub_rows])
    pub_table = _table_from_columns(
        TYPE_PUBLICATION_STATUS_SCHEMA,
        {
            "type_id": [row[0] for row in pub_rows],
            "group_id": [row[1] for row in pub_rows],
            "published": [row[2] for row in pub_rows],
        },
    )

    dim_table: pa.Table | None = None
    if build_dimension:
        dim_rows.sort(key=lambda row: row[0])
        dim_table = _table_from_columns(
            TYPES_SCHEMA,
            {
                "type_id": [row[0] for row in dim_rows],
                "name_en": [row[1] for row in dim_rows],
                "description_en": [row[2] for row in dim_rows],
                "group_id": [row[3] for row in dim_rows],
                "category_id": [row[4] for row in dim_rows],
                "market_group_id": [row[5] for row in dim_rows],
                "published": [row[6] for row in dim_rows],
                "volume": [row[7] for row in dim_rows],
                "icon_id": [row[8] for row in dim_rows],
                "meta_group_id": [row[9] for row in dim_rows],
            },
        )

    return dim_table, pub_table, type_pub_hash, len(pub_rows), stub_count


def _project_groups(
    payload: dict[str, Any],
    *,
    build_dimension: bool,
) -> tuple[pa.Table | None, pa.Table, str, int]:
    seen_ids: set[int] = set()
    dim_rows: list[tuple[int, str | None, int | None, bool, int | None]] = []
    pub_rows: list[tuple[int, bool]] = []

    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"groups.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        group_id = _require_int(rec.get("group_id"), field_label=f"groups.json[{key}].group_id")
        if group_id in seen_ids:
            raise ReferenceArchiveValidationError(f"groups.json has duplicate group_id={group_id}")
        seen_ids.add(group_id)

        published = _require_bool(rec.get("published"), field_label=f"groups.json[{key}].published")
        pub_rows.append((group_id, published))

        if build_dimension:
            dim_rows.append(
                (
                    group_id,
                    _english_text(rec.get("name"), field_label=f"groups.json[{key}].name"),
                    _optional_int(rec.get("category_id"), field_label=f"groups.json[{key}].category_id"),
                    published,
                    _optional_int(rec.get("icon_id"), field_label=f"groups.json[{key}].icon_id"),
                )
            )

    pub_rows.sort(key=lambda row: row[0])
    group_pub_hash = _canonical_sha256([[row[0], row[1]] for row in pub_rows])
    pub_table = _table_from_columns(
        GROUP_PUBLICATION_STATUS_SCHEMA,
        {
            "group_id": [row[0] for row in pub_rows],
            "published": [row[1] for row in pub_rows],
        },
    )

    dim_table: pa.Table | None = None
    if build_dimension:
        dim_rows.sort(key=lambda row: row[0])
        dim_table = _table_from_columns(
            GROUPS_SCHEMA,
            {
                "group_id": [row[0] for row in dim_rows],
                "name_en": [row[1] for row in dim_rows],
                "category_id": [row[2] for row in dim_rows],
                "published": [row[3] for row in dim_rows],
                "icon_id": [row[4] for row in dim_rows],
            },
        )

    return dim_table, pub_table, group_pub_hash, len(pub_rows)


def _project_regions(payload: dict[str, Any], *, build_dimension: bool) -> tuple[pa.Table | None, int]:
    seen_ids: set[int] = set()
    rows: list[tuple[int, str | None, str | None, str | None, int | None, int | None]] = []
    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"regions.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        region_id = _require_int(rec.get("region_id"), field_label=f"regions.json[{key}].region_id")
        if region_id in seen_ids:
            raise ReferenceArchiveValidationError(f"regions.json has duplicate region_id={region_id}")
        seen_ids.add(region_id)
        if build_dimension:
            rows.append(
                (
                    region_id,
                    _english_text(rec.get("name"), field_label=f"regions.json[{key}].name"),
                    _english_text(rec.get("description"), field_label=f"regions.json[{key}].description"),
                    _optional_str(rec.get("universe_id"), field_label=f"regions.json[{key}].universe_id"),
                    _optional_int(rec.get("faction_id"), field_label=f"regions.json[{key}].faction_id"),
                    _optional_int(rec.get("wormhole_class_id"), field_label=f"regions.json[{key}].wormhole_class_id"),
                )
            )
    if not build_dimension:
        return None, len(seen_ids)
    rows.sort(key=lambda row: row[0])
    table = _table_from_columns(
        REGIONS_SCHEMA,
        {
            "region_id": [row[0] for row in rows],
            "name_en": [row[1] for row in rows],
            "description_en": [row[2] for row in rows],
            "universe_id": [row[3] for row in rows],
            "faction_id": [row[4] for row in rows],
            "wormhole_class_id": [row[5] for row in rows],
        },
    )
    return table, len(rows)


def _project_categories(payload: dict[str, Any], *, build_dimension: bool) -> tuple[pa.Table | None, int]:
    seen_ids: set[int] = set()
    rows: list[tuple[int, str | None, bool, int | None]] = []
    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"categories.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        category_id = _require_int(rec.get("category_id"), field_label=f"categories.json[{key}].category_id")
        if category_id in seen_ids:
            raise ReferenceArchiveValidationError(f"categories.json has duplicate category_id={category_id}")
        seen_ids.add(category_id)
        published = _require_bool(rec.get("published"), field_label=f"categories.json[{key}].published")
        if build_dimension:
            rows.append(
                (
                    category_id,
                    _english_text(rec.get("name"), field_label=f"categories.json[{key}].name"),
                    published,
                    _optional_int(rec.get("icon_id"), field_label=f"categories.json[{key}].icon_id"),
                )
            )
    if not build_dimension:
        return None, len(seen_ids)
    rows.sort(key=lambda row: row[0])
    table = _table_from_columns(
        CATEGORIES_SCHEMA,
        {
            "category_id": [row[0] for row in rows],
            "name_en": [row[1] for row in rows],
            "published": [row[2] for row in rows],
            "icon_id": [row[3] for row in rows],
        },
    )
    return table, len(rows)


def _project_market_groups(payload: dict[str, Any], *, build_dimension: bool) -> tuple[pa.Table | None, int]:
    seen_ids: set[int] = set()
    rows: list[tuple[int, str | None, str | None, int | None, bool | None, int | None]] = []
    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"market_groups.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        market_group_id = _require_int(
            rec.get("market_group_id"),
            field_label=f"market_groups.json[{key}].market_group_id",
        )
        if market_group_id in seen_ids:
            raise ReferenceArchiveValidationError(f"market_groups.json has duplicate market_group_id={market_group_id}")
        seen_ids.add(market_group_id)
        if build_dimension:
            rows.append(
                (
                    market_group_id,
                    _english_text(rec.get("name"), field_label=f"market_groups.json[{key}].name"),
                    _english_text(rec.get("description"), field_label=f"market_groups.json[{key}].description"),
                    _optional_int(rec.get("parent_group_id"), field_label=f"market_groups.json[{key}].parent_group_id"),
                    _optional_bool(rec.get("has_types"), field_label=f"market_groups.json[{key}].has_types"),
                    _optional_int(rec.get("icon_id"), field_label=f"market_groups.json[{key}].icon_id"),
                )
            )
    if not build_dimension:
        return None, len(seen_ids)
    rows.sort(key=lambda row: row[0])
    table = _table_from_columns(
        MARKET_GROUPS_SCHEMA,
        {
            "market_group_id": [row[0] for row in rows],
            "name_en": [row[1] for row in rows],
            "description_en": [row[2] for row in rows],
            "parent_group_id": [row[3] for row in rows],
            "has_types": [row[4] for row in rows],
            "icon_id": [row[5] for row in rows],
        },
    )
    return table, len(rows)


def _project_meta_groups(payload: dict[str, Any], *, build_dimension: bool) -> tuple[pa.Table | None, int]:
    seen_ids: set[int] = set()
    rows: list[tuple[int, str | None, str | None, int | None]] = []
    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"meta_groups.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        meta_group_id = _require_int(
            rec.get("meta_group_id"),
            field_label=f"meta_groups.json[{key}].meta_group_id",
        )
        if meta_group_id in seen_ids:
            raise ReferenceArchiveValidationError(f"meta_groups.json has duplicate meta_group_id={meta_group_id}")
        seen_ids.add(meta_group_id)
        if build_dimension:
            rows.append(
                (
                    meta_group_id,
                    _english_text(rec.get("name"), field_label=f"meta_groups.json[{key}].name"),
                    _english_text(rec.get("description"), field_label=f"meta_groups.json[{key}].description"),
                    _optional_int(rec.get("icon_id"), field_label=f"meta_groups.json[{key}].icon_id"),
                )
            )
    if not build_dimension:
        return None, len(seen_ids)
    rows.sort(key=lambda row: row[0])
    table = _table_from_columns(
        META_GROUPS_SCHEMA,
        {
            "meta_group_id": [row[0] for row in rows],
            "name_en": [row[1] for row in rows],
            "description_en": [row[2] for row in rows],
            "icon_id": [row[3] for row in rows],
        },
    )
    return table, len(rows)


def _iter_blueprint_items(raw: Any, *, field_label: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        items: list[Any] = list(raw.values())
    elif isinstance(raw, list):
        items = raw
    else:
        raise ReferenceArchiveValidationError(f"{field_label} must be a dict or list, got {type(raw).__name__}")
    validated: list[dict[str, Any]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise ReferenceArchiveValidationError(
                f"{field_label}[{idx}] must be a JSON object, got {type(entry).__name__}"
            )
        validated.append(entry)
    return validated


def _project_blueprints(payload: dict[str, Any]) -> tuple[ManufacturingProjection, int]:
    """Validate and project blueprints.json into manufacturing-only activities, materials, and products."""
    seen_blueprints: set[int] = set()
    activity_rows: list[tuple[int, str, int | None, int | None, int, int]] = []
    material_rows: list[tuple[int, str, int, int]] = []
    product_rows: list[tuple[int, str, int, int]] = []

    for key, rec in payload.items():
        if not isinstance(rec, dict):
            raise ReferenceArchiveValidationError(
                f"blueprints.json entry {key!r} must be a JSON object, got {type(rec).__name__}"
            )
        blueprint_type_id = _require_int(
            rec.get("blueprint_type_id"),
            field_label=f"blueprints.json[{key}].blueprint_type_id",
        )
        if blueprint_type_id in seen_blueprints:
            raise ReferenceArchiveValidationError(
                f"blueprints.json has duplicate blueprint_type_id={blueprint_type_id}"
            )
        seen_blueprints.add(blueprint_type_id)

        activities = rec.get("activities")
        if activities is None:
            continue
        if not isinstance(activities, dict):
            raise ReferenceArchiveValidationError(
                f"blueprints.json[{key}].activities must be a JSON object, got {type(activities).__name__}"
            )
        mfg = activities.get("manufacturing")
        if mfg is None:
            continue
        if not isinstance(mfg, dict):
            raise ReferenceArchiveValidationError(
                f"blueprints.json[{key}].activities.manufacturing must be a JSON object, got {type(mfg).__name__}"
            )

        max_prod_limit = _optional_int(
            rec.get("max_production_limit"),
            field_label=f"blueprints.json[{key}].max_production_limit",
        )
        mfg_time = _optional_int(
            mfg.get("time"),
            field_label=f"blueprints.json[{key}].activities.manufacturing.time",
        )

        raw_materials = _iter_blueprint_items(
            mfg.get("materials"),
            field_label=f"blueprints.json[{key}].activities.manufacturing.materials",
        )
        seen_materials: set[int] = set()
        for entry in raw_materials:
            mat_type_id = _require_int(
                entry.get("type_id"),
                field_label=f"blueprints.json[{key}].activities.manufacturing.materials.type_id",
            )
            qty = _require_int(
                entry.get("quantity"),
                field_label=f"blueprints.json[{key}].activities.manufacturing.materials.quantity",
            )
            if qty <= 0:
                raise ReferenceArchiveValidationError(
                    f"blueprints.json[{key}] material type_id={mat_type_id} has non-positive quantity={qty}"
                )
            if mat_type_id in seen_materials:
                raise ReferenceArchiveValidationError(
                    f"blueprints.json[{key}] has duplicate material type_id={mat_type_id}"
                )
            seen_materials.add(mat_type_id)
            material_rows.append((blueprint_type_id, "manufacturing", mat_type_id, qty))

        raw_products = _iter_blueprint_items(
            mfg.get("products"),
            field_label=f"blueprints.json[{key}].activities.manufacturing.products",
        )
        seen_products: set[int] = set()
        for entry in raw_products:
            prod_type_id = _require_int(
                entry.get("type_id"),
                field_label=f"blueprints.json[{key}].activities.manufacturing.products.type_id",
            )
            qty = _require_int(
                entry.get("quantity"),
                field_label=f"blueprints.json[{key}].activities.manufacturing.products.quantity",
            )
            if qty <= 0:
                raise ReferenceArchiveValidationError(
                    f"blueprints.json[{key}] product type_id={prod_type_id} has non-positive quantity={qty}"
                )
            if prod_type_id in seen_products:
                raise ReferenceArchiveValidationError(
                    f"blueprints.json[{key}] has duplicate product type_id={prod_type_id}"
                )
            seen_products.add(prod_type_id)
            product_rows.append((blueprint_type_id, "manufacturing", prod_type_id, qty))

        activity_rows.append(
            (
                blueprint_type_id,
                "manufacturing",
                max_prod_limit,
                mfg_time,
                len(seen_materials),
                len(seen_products),
            )
        )

    activity_rows.sort(key=lambda row: row[0])
    material_rows.sort(key=lambda row: (row[0], row[2]))
    product_rows.sort(key=lambda row: (row[0], row[2]))

    manufacturing_hash = _canonical_sha256(
        {
            "activities": [[r[0], r[2], r[3], r[4], r[5]] for r in activity_rows],
            "materials": [[r[0], r[2], r[3]] for r in material_rows],
            "products": [[r[0], r[2], r[3]] for r in product_rows],
        }
    )

    activities_table = _table_from_columns(
        MANUFACTURING_ACTIVITIES_SCHEMA,
        {
            "blueprint_type_id": [r[0] for r in activity_rows],
            "activity": [r[1] for r in activity_rows],
            "max_production_limit": [r[2] for r in activity_rows],
            "manufacturing_time": [r[3] for r in activity_rows],
            "material_count": [r[4] for r in activity_rows],
            "product_count": [r[5] for r in activity_rows],
        },
    )
    materials_table = _table_from_columns(
        MANUFACTURING_MATERIALS_SCHEMA,
        {
            "blueprint_type_id": [r[0] for r in material_rows],
            "activity": [r[1] for r in material_rows],
            "material_type_id": [r[2] for r in material_rows],
            "quantity": [r[3] for r in material_rows],
        },
    )
    products_table = _table_from_columns(
        MANUFACTURING_PRODUCTS_SCHEMA,
        {
            "blueprint_type_id": [r[0] for r in product_rows],
            "activity": [r[1] for r in product_rows],
            "product_type_id": [r[2] for r in product_rows],
            "quantity": [r[3] for r in product_rows],
        },
    )

    return (
        ManufacturingProjection(
            manufacturing_hash=manufacturing_hash,
            activities=activities_table,
            materials=materials_table,
            products=products_table,
        ),
        len(activity_rows),
    )


def parse_and_project_reference_archive(
    archive_path: Path,
    *,
    project_dimensions: bool = True,
    expected_members: Collection[str] | None = None,
) -> ProjectedReferenceExtract:
    """Stream one .tar.xz reference archive, validate tracked members, and project to Arrow tables."""
    target_members = (
        REQUIRED_COMPLETE_MEMBERS.intersection(expected_members)
        if expected_members is not None
        else REQUIRED_COMPLETE_MEMBERS
    )

    present_members: set[str] = set()
    empty_members: list[str] = []
    dimension_tables: dict[str, pa.Table] = {}
    manufacturing: ManufacturingProjection | None = None
    type_pub_table: pa.Table | None = None
    type_pub_hash: str | None = None
    group_pub_table: pa.Table | None = None
    group_pub_hash: str | None = None
    filtered_type_stub_count = 0

    try:
        with tarfile.open(archive_path, mode="r|xz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                name = _normalize_member_name(member.name)
                if name not in target_members:
                    continue
                extracted = tar.extractfile(member)
                if extracted is None:
                    raise ReferenceArchiveValidationError(
                        f"Unable to read {name} from reference archive {archive_path.name}"
                    )
                with extracted:
                    raw_bytes = extracted.read()

                present_members.add(name)
                payload = _parse_json_object(raw_bytes, member_name=name, archive_name=archive_path.name)
                del raw_bytes

                if name == "types.json":
                    dim_table, type_pub_table, type_pub_hash, row_count, filtered_type_stub_count = _project_types(
                        payload,
                        build_dimension=project_dimensions,
                    )
                    if filtered_type_stub_count > 0:
                        logger.warning(
                            "Filtered %d null-type_id Hoboleaks stub record(s) from types.json in %s",
                            filtered_type_stub_count,
                            archive_path.name,
                        )
                    if row_count == 0:
                        empty_members.append(name)
                    elif dim_table is not None:
                        dimension_tables["types"] = dim_table
                elif name == "groups.json":
                    dim_table, group_pub_table, group_pub_hash, row_count = _project_groups(
                        payload,
                        build_dimension=project_dimensions,
                    )
                    if row_count == 0:
                        empty_members.append(name)
                    elif dim_table is not None:
                        dimension_tables["groups"] = dim_table
                elif name == "regions.json":
                    dim_table, row_count = _project_regions(payload, build_dimension=project_dimensions)
                    if row_count == 0:
                        empty_members.append(name)
                    elif dim_table is not None:
                        dimension_tables["regions"] = dim_table
                elif name == "categories.json":
                    dim_table, row_count = _project_categories(payload, build_dimension=project_dimensions)
                    if row_count == 0:
                        empty_members.append(name)
                    elif dim_table is not None:
                        dimension_tables["categories"] = dim_table
                elif name == "market_groups.json":
                    dim_table, row_count = _project_market_groups(payload, build_dimension=project_dimensions)
                    if row_count == 0:
                        empty_members.append(name)
                    elif dim_table is not None:
                        dimension_tables["market_groups"] = dim_table
                elif name == "meta_groups.json":
                    dim_table, row_count = _project_meta_groups(payload, build_dimension=project_dimensions)
                    if row_count == 0:
                        empty_members.append(name)
                    elif dim_table is not None:
                        dimension_tables["meta_groups"] = dim_table
                elif name == "blueprints.json":
                    mfg_proj, mfg_count = _project_blueprints(payload)
                    if mfg_count == 0:
                        empty_members.append(name)
                    else:
                        manufacturing = mfg_proj

                del payload
                if present_members == target_members:
                    break
    except ReferenceArchiveValidationError:
        raise
    except (tarfile.TarError, lzma.LZMAError, EOFError, OSError) as exc:
        raise ReferenceArchiveValidationError(
            f"Corrupt or unreadable reference archive {archive_path.name}: {exc}"
        ) from exc

    missing_members = tuple(sorted(REQUIRED_COMPLETE_MEMBERS - present_members))
    sorted_empty = tuple(sorted(empty_members))
    is_complete = not missing_members and not sorted_empty

    if sorted_empty:
        logger.warning(
            "Reference archive %s has empty tracked member(s): %s; extract will not be marked complete",
            archive_path.name,
            ", ".join(sorted_empty),
        )

    # Clear historical projections for empty members so empty snapshots are not published as valid state
    if "types.json" in sorted_empty:
        type_pub_table = None
        type_pub_hash = None
    if "groups.json" in sorted_empty:
        group_pub_table = None
        group_pub_hash = None

    final_dimensions = dimension_tables if (project_dimensions and is_complete) else None

    return ProjectedReferenceExtract(
        dimensions=final_dimensions,
        manufacturing=manufacturing,
        type_publication_status=type_pub_table,
        type_publication_hash=type_pub_hash,
        group_publication_status=group_pub_table,
        group_publication_hash=group_pub_hash,
        is_complete=is_complete,
        missing_members=missing_members,
        empty_members=sorted_empty,
        filtered_type_stub_count=filtered_type_stub_count,
    )


def write_reference_parquet(table: pa.Table, dest_path: Path) -> None:
    """Write a validated reference Arrow table to a compact Parquet file."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, dest_path, compression="zstd")
