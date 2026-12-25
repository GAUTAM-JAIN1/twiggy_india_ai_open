"""Validate official v1 catalog records and adapt them to the commerce API."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.normalization import allergen_key

DietLiteral = Literal["veg", "jain", "eggetarian", "nonveg"]
SpiceLiteral = Literal["mild", "medium", "spicy", "extra_spicy"]


def _parse_str_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith("["):
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(v).strip() for v in parsed if str(v).strip()]
        sep = ";" if ";" in raw else "|" if "|" in raw else ","
        return [part.strip() for part in raw.split(sep) if part.strip()]
    raise ValueError(f"Expected list or string for list field, got {type(value).__name__}")


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        vl = value.strip().lower()
        if vl in {"true", "1", "yes", "y"}:
            return True
        if vl in {"false", "0", "no", "n"}:
            return False
    raise ValueError(f"Cannot parse boolean from {value!r}")


class RestaurantRecord(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    city: str = Field(min_length=1, max_length=100)
    price_band: int | None = Field(default=None, ge=1, le=4)
    area: str = Field(default="", max_length=150)
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    cuisines: list[str] = Field(default_factory=list)
    rating: float = Field(default=4.0, ge=0.0, le=5.0)
    is_open: bool = True
    open_hours: str = Field(default="09:00 - 23:00", max_length=100)
    description: str = ""

    @field_validator("cuisines", mode="before")
    @classmethod
    def normalize_cuisines(cls, v: Any) -> list[str]:
        return _parse_str_list(v)

    @field_validator("is_open", mode="before")
    @classmethod
    def normalize_is_open(cls, v: Any) -> bool:
        return _parse_bool(v)


class DishRecord(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    restaurant_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    description: str = ""
    cuisine: str = Field(default="Indian", max_length=100)
    diet_type: DietLiteral
    is_jain_friendly: bool = False
    spice_score: int | None = Field(default=None, ge=0, le=5)
    spice_level: SpiceLiteral = "medium"
    allergens: list[str] = Field(default_factory=list)
    price_inr: int = Field(ge=1)
    prep_time_mins: int = Field(default=20, ge=1, le=240)
    rating: float = Field(default=4.0, ge=0.0, le=5.0)
    is_available: bool = True

    @field_validator("allergens", mode="before")
    @classmethod
    def normalize_allergens(cls, v: Any) -> list[str]:
        return [allergen_key(item) for item in _parse_str_list(v)]

    @field_validator("diet_type", mode="before")
    @classmethod
    def normalize_diet(cls, v: Any) -> str:
        val = str(v).strip().lower().replace("-", "").replace("_", "")
        if val in {"nonvegetarian", "nonveg"}:
            return "nonveg"
        if val in {"vegetarian", "veg"}:
            return "veg"
        if val == "egg":
            return "eggetarian"
        return val

    @field_validator("spice_level", mode="before")
    @classmethod
    def normalize_spice(cls, v: Any) -> str:
        return str(v).strip().lower().replace(" ", "_").replace("-", "_")

    @field_validator("is_jain_friendly", "is_available", mode="before")
    @classmethod
    def normalize_bools(cls, v: Any) -> bool:
        return _parse_bool(v)


def _read_raw_records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            # Support wrapped payloads such as {"restaurants": [...]} or {"items": [...]}
            for key in ("restaurants", "dishes", "items", "data"):
                if key in data and isinstance(data[key], list):
                    return data[key]
            raise ValueError(f"Unsupported JSON object structure in {path}")
        if not isinstance(data, list):
            raise ValueError(f"Expected JSON list in {path}")
        return data
    if suffix == ".csv":
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            return [dict(row) for row in reader]
    raise ValueError(f"Unsupported dataset file format '{suffix}' for {path}. Use .json or .csv.")


def load_restaurants(path: Path) -> list[RestaurantRecord]:
    records = []
    for row in _read_raw_records(path):
        if "cuisine" in row:
            _require_fields(
                row, "id name city cuisine lat lng rating is_open open_hours description price_band"
            )
            row["cuisines"] = [row.pop("cuisine")]
        records.append(RestaurantRecord.model_validate(row))
    return records


def _require_fields(row, names):
    missing = [k for k in names.split() if row.get(k) is None]
    if missing:
        raise ValueError(f"Missing required fields {missing} on {row.get('id')}")


# The source includes 0 (no heat). Retain the exact number alongside the API bucket.
SPICE_BUCKETS = {0: "mild", 1: "mild", 2: "medium", 3: "medium", 4: "spicy", 5: "extra_spicy"}


def load_dishes(path: Path, restaurants: list[RestaurantRecord] | None = None) -> list[DishRecord]:
    rows = _read_raw_records(path)
    if restaurants is None and any("veg_type" in row for row in rows):
        restaurants = load_restaurants(path.with_name("restaurants" + path.suffix))
    by_id = {r.id: r for r in restaurants or []}
    records = []
    for row in rows:
        if "veg_type" in row:
            _require_fields(
                row,
                "id restaurant_id name veg_type jain_friendly spice_level allergens price prep_minutes rating",
            )
            restaurant = by_id.get(row["restaurant_id"])
            if not restaurant or len(restaurant.cuisines) != 1:
                raise ValueError(f"Missing restaurant or ambiguous cuisine for {row['id']}")
            friendly = _parse_bool(row.pop("jain_friendly"))
            veg = row.pop("veg_type")
            if veg not in {"veg", "nonveg", "egg"} or (friendly and veg != "veg"):
                raise ValueError(f"Inconsistent diet fields on {row['id']}")
            score = row.pop("spice_level")
            if not str(score).isdecimal() or int(score) not in SPICE_BUCKETS:
                raise ValueError(f"Invalid spice score on {row['id']}")
            row.update(
                cuisine=restaurant.cuisines[0],
                diet_type="jain" if friendly else veg,
                is_jain_friendly=friendly,
                price_inr=row.pop("price"),
                prep_time_mins=row.pop("prep_minutes"),
                spice_score=int(score),
                spice_level=SPICE_BUCKETS[int(score)],
            )
        records.append(DishRecord.model_validate(row))
    return records


def validate_referential_integrity(
    restaurants: list[RestaurantRecord], dishes: list[DishRecord]
) -> None:
    if not restaurants or not dishes:
        raise ValueError("Refusing to seed an empty catalog")
    rest_ids = {r.id for r in restaurants}
    if len(rest_ids) != len(restaurants):
        raise ValueError("Duplicate restaurant IDs found in dataset.")
    dish_ids = set()
    missing_refs: set[str] = set()
    for d in dishes:
        if d.id in dish_ids:
            raise ValueError(f"Duplicate dish ID found: {d.id}")
        dish_ids.add(d.id)
        if d.restaurant_id not in rest_ids:
            missing_refs.add(d.restaurant_id)
    if missing_refs:
        sample = sorted(missing_refs)[:5]
        raise ValueError(f"Dishes reference missing restaurant_ids: {sample}")
