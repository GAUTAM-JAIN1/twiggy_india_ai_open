from __future__ import annotations

import math

import pytest
from httpx import AsyncClient

from app.services.commerce_service import (
    calculate_eta_mins,
    haversine_km,
    haversine_travel_time_mins,
)


def test_deterministic_eta_math() -> None:
    # Indiranagar (Bengaluru) to Koramangala (~4.45 km)
    dist = haversine_km(12.9716, 77.6412, 12.9352, 77.6245)
    assert 4.0 < dist < 5.0

    # Same coordinates -> 0 km, travel time = pickup buffer (5 mins)
    assert haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == 0.0
    assert haversine_travel_time_mins(12.9716, 77.5946, 12.9716, 77.5946) == 5

    # Exact formula verification with explicit parameters
    travel = haversine_travel_time_mins(
        12.9716, 77.6412, 12.9352, 77.6245, avg_speed_kmh=25.0, pickup_buffer_mins=5
    )
    expected_travel = math.ceil((dist / 25.0) * 60.0) + 5
    assert travel == expected_travel

    eta = calculate_eta_mins(22, 12.9716, 77.6412, 12.9352, 77.6245)
    assert eta == 22 + travel


@pytest.mark.asyncio
async def test_search_filters_and_eta_returned(client: AsyncClient) -> None:
    tok = (
        await client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": ["peanuts"], "city": "Mumbai", "budget": 500},
        )
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    res = await client.get(
        "/api/restaurants",
        headers=headers,
        params={
            "city": "Mumbai",
            "diet": "jain",
            "only_open": "true",
            "exclude_allergens": "peanuts",
            "min_rating": 3.5,
            "max_eta_mins": 90,
        },
    )
    assert res.status_code == 200
    rests = res.json()
    assert len(rests) > 0
    for r in rests:
        assert r["city"] == "Mumbai"
        assert r["is_open"] is True
        assert r["rating"] >= 3.5
        assert r["eta_mins"] is not None and r["eta_mins"] <= 90

    # Dish search strictly respects diet, spice, allergen exclusion, and max_price
    dishes_resp = await client.get(
        "/api/dishes/search",
        headers=headers,
        params={
            "city": "Mumbai",
            "diet": "jain",
            "max_price": 300,
            "spice_level": "mild",
            "exclude_allergens": "peanuts,tree_nuts",
            "only_open": "true",
        },
    )
    assert dishes_resp.status_code == 200
    dishes = dishes_resp.json()
    assert len(dishes) > 0
    for d in dishes:
        assert d["is_jain_friendly"] is True
        assert d["price_inr"] <= 300
        assert d["spice_level"] == "mild"
        assert "peanuts" not in d["allergens"]
        assert "tree_nuts" not in d["allergens"]
        assert d["restaurant_is_open"] is True


@pytest.mark.asyncio
async def test_closed_restaurant_rejected_and_single_restaurant_cart(client: AsyncClient) -> None:
    tok = (
        await client.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Delhi", "budget": 1000},
        )
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    all_delhi = (await client.get("/api/restaurants", headers=headers, params={"city": "Delhi", "limit": 20})).json()
    closed_rest = next(r for r in all_delhi if not r["is_open"])
    open_rests = [r for r in all_delhi if r["is_open"]]
    assert len(open_rests) >= 2

    # Attempt adding dish from a closed restaurant -> 400 RESTAURANT_CLOSED
    closed_menu = (await client.get(f"/api/restaurants/{closed_rest['id']}/menu", headers=headers)).json()
    closed_dish = closed_menu["dishes"][0]
    bad_add = await client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": closed_dish["id"], "quantity": 1},
    )
    assert bad_add.status_code == 400
    assert bad_add.json()["detail"]["code"] == "RESTAURANT_CLOSED"

    # Add dish from open restaurant 1 -> succeeds
    menu1 = (
        await client.get(f"/api/restaurants/{open_rests[0]['id']}/menu", headers=headers, params={"only_available": "true"})
    ).json()
    dish1 = menu1["dishes"][0]
    add1 = await client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": dish1["id"], "quantity": 1},
    )
    assert add1.status_code == 200
    assert add1.json()["restaurant_id"] == open_rests[0]["id"]

    # Add dish from open restaurant 2 without replace_cart -> 409 DIFFERENT_RESTAURANT_CART
    menu2 = (
        await client.get(f"/api/restaurants/{open_rests[1]['id']}/menu", headers=headers, params={"only_available": "true"})
    ).json()
    dish2 = menu2["dishes"][0]
    conflict = await client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": dish2["id"], "quantity": 1},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "DIFFERENT_RESTAURANT_CART"

    # With replace_cart=True -> swaps cleanly
    swap = await client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": dish2["id"], "quantity": 2, "replace_cart": True},
    )
    assert swap.status_code == 200
    assert swap.json()["restaurant_id"] == open_rests[1]["id"]
    assert swap.json()["item_count"] == 2
