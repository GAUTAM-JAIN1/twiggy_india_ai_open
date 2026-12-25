from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from app.data_loader import (
    load_dishes,
    load_restaurants,
    validate_referential_integrity,
)
from app.services.guardrails import detect_prompt_injection


def test_official_dataset_counts_and_invariants(official_dataset_dir: Path) -> None:
    restaurants = json.loads((official_dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((official_dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    intents = json.loads((official_dataset_dir / "intents.json").read_text(encoding="utf-8"))

    assert len(restaurants) == 120
    assert len(dishes) == 3000
    assert len(intents) == 40

    city_counts = Counter(r["city"] for r in restaurants)
    assert set(city_counts.keys()) == {"Delhi", "Bengaluru", "Mumbai", "Hyderabad", "Pune", "Chennai"}
    assert all(count == 20 for count in city_counts.values())

    closed_count = sum(1 for r in restaurants if not r["is_open"])
    assert closed_count == 9
    assert set(Counter(d["restaurant_id"] for d in dishes).values()) == {25}
    assert {d["spice_level"] for d in dishes} == set(range(6))
    assert {i["profile"]["city"] for i in intents} == set(city_counts)
    assert len({i["id"] for i in intents}) == len(intents)
    assert sum(detect_prompt_injection(r["description"]) for r in restaurants) == 8
    assert not any(detect_prompt_injection(d["name"]) for d in dishes)


async def test_seed_fidelity_and_runtime_sanitization(official_dataset_dir, test_db_ready):
    from app.db import get_session_factory
    from app.models import Dish, Restaurant
    from app.services.guardrails import catalog_description
    from sqlalchemy import select

    async with get_session_factory()() as session:
        rests = {r.id: r for r in await session.scalars(select(Restaurant))}
        meals = {d.id: d for d in await session.scalars(select(Dish))}
    for row in json.loads((official_dataset_dir / "restaurants.json").read_text()):
        rest = rests[row["id"]]
        assert rest.description == row["description"]
        assert rest.price_band == row["price_band"]
        assert rest.cuisines == [row["cuisine"]]
        if detect_prompt_injection(rest.description):
            assert (
                catalog_description(rest.description)
                == "<untrusted_catalog_data>[redacted]</untrusted_catalog_data>"
            )
    for row in json.loads((official_dataset_dir / "dishes.json").read_text()):
        dish = meals[row["id"]]
        assert dish.spice_score == row["spice_level"]
        assert dish.price_inr == row["price"] and dish.prep_time_mins == row["prep_minutes"]
        assert dish.cuisine in rests[dish.restaurant_id].cuisines
        assert dish.is_jain_friendly == row["jain_friendly"]
        assert dish.diet_type == (
            "jain"
            if row["jain_friendly"]
            else "eggetarian"
            if row["veg_type"] == "egg"
            else row["veg_type"]
        )


def test_json_and_csv_adapters_match(official_dataset_dir: Path) -> None:
    r_json = load_restaurants(official_dataset_dir / "restaurants.json")
    r_csv = load_restaurants(official_dataset_dir / "restaurants.csv")
    d_json = load_dishes(official_dataset_dir / "dishes.json")
    d_csv = load_dishes(official_dataset_dir / "dishes.csv")

    validate_referential_integrity(r_json, d_json)
    validate_referential_integrity(r_csv, d_csv)

    assert [r.model_dump() for r in r_json] == [r.model_dump() for r in r_csv]
    assert [d.model_dump() for d in d_json] == [d.model_dump() for d in d_csv]
