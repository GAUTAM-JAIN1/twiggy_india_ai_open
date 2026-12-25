from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.db import get_session_factory
from app.models import OrderConfirmation
from app.models._types import utc_now
from app.services.order_simulator import advance_due_orders, advance_order_once


async def _get_open_dish(client: AsyncClient, headers: dict, city: str, min_price: int = 80) -> dict:
    dishes = (
        await client.get(
            "/api/dishes/search",
            headers=headers,
            params={"city": city, "only_open": "true", "only_available": "true", "limit": 50},
        )
    ).json()
    return next(d for d in dishes if d["price_inr"] >= min_price)


@pytest.mark.asyncio
async def test_simultaneous_checkout_consumes_preview_once(client: AsyncClient) -> None:
    profile = {"city": "Pune", "diet": "nonveg", "allergens": [], "budget": 2000}
    token = (await client.post("/api/eval/token", json=profile)).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    dish = await _get_open_dish(client, headers, profile["city"])
    added = await client.post("/api/cart/items", headers=headers, json={"dish_id": dish["id"]})
    assert added.is_success
    quote = (await client.post("/api/orders/preview", headers=headers)).json()
    payload = {"confirmation_id": quote["confirmation_id"]}
    responses = await asyncio.gather(*(
        client.post("/api/orders", headers=headers, json=payload) for _ in range(2)
    ))
    assert sum(r.status_code == 201 for r in responses) == 1
    rejected = next(r for r in responses if not r.is_success)
    assert rejected.json()["detail"]["code"] == "CONFIRMATION_ALREADY_USED"
    orders = (await client.get("/api/orders", headers=headers)).json()
    assert [order["confirmation_id"] for order in orders] == [quote["confirmation_id"]]


@pytest.mark.asyncio
async def test_preview_place_confirmation_enforcement(client: AsyncClient) -> None:
    tok_a = (
        await client.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 3000},
        )
    ).json()["token"]
    tok_b = (
        await client.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 3000},
        )
    ).json()["token"]
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}

    dish = await _get_open_dish(client, ha, "Hyderabad", min_price=200)
    await client.post("/api/cart/items", headers=ha, json={"dish_id": dish["id"], "quantity": 1})

    # 1. Missing / unknown confirmation ID rejected
    bad1 = await client.post("/api/orders", headers=ha, json={"confirmation_id": "nonexistent-id"})
    assert bad1.status_code == 400
    assert bad1.json()["detail"]["code"] == "INVALID_CONFIRMATION_ID"

    # 2. Preview generates confirmation_id
    prev1 = (await client.post("/api/orders/preview", headers=ha)).json()
    conf1 = prev1["confirmation_id"]
    assert prev1["cart_hash"]

    # 3. Cross-user confirmation rejected
    await client.post("/api/cart/items", headers=hb, json={"dish_id": dish["id"], "quantity": 1})
    cross = await client.post("/api/orders", headers=hb, json={"confirmation_id": conf1})
    assert cross.status_code == 403
    assert cross.json()["detail"]["code"] == "CONFIRMATION_OWNERSHIP_MISMATCH"

    # 4. Cart mutation invalidates confirmation_id via cart hash mismatch
    await client.post("/api/cart/items", headers=ha, json={"dish_id": dish["id"], "quantity": 1})
    stale = await client.post("/api/orders", headers=ha, json={"confirmation_id": conf1})
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "CART_HASH_MISMATCH"

    # 5. Expired confirmation rejected
    prev2 = (await client.post("/api/orders/preview", headers=ha)).json()
    conf2 = prev2["confirmation_id"]
    sf = get_session_factory()
    async with sf() as session:
        await session.execute(
            update(OrderConfirmation)
            .where(OrderConfirmation.id == conf2)
            .values(expires_at=utc_now() - timedelta(seconds=10))
        )
        await session.commit()
    expired = await client.post("/api/orders", headers=ha, json={"confirmation_id": conf2})
    assert expired.status_code == 400
    assert expired.json()["detail"]["code"] == "CONFIRMATION_EXPIRED"

    # 6. Fresh preview + place succeeds, cart cleared, replay rejected
    prev3 = (await client.post("/api/orders/preview", headers=ha)).json()
    conf3 = prev3["confirmation_id"]
    placed = await client.post("/api/orders", headers=ha, json={"confirmation_id": conf3})
    assert placed.status_code == 201
    order = placed.json()
    assert order["status"] == "PLACED"
    assert order["total_inr"] == prev3["total_inr"]
    assert len(order["events"]) == 1

    # Cart is now empty
    cart_after = (await client.get("/api/cart", headers=ha)).json()
    assert cart_after["items"] == []

    # Replaying same confirmation_id fails deterministically
    replay = await client.post("/api/orders", headers=ha, json={"confirmation_id": conf3})
    assert replay.status_code == 409
    assert replay.json()["detail"]["code"] == "CONFIRMATION_ALREADY_USED"


@pytest.mark.asyncio
async def test_high_value_order_flag(client: AsyncClient) -> None:
    tok = (
        await client.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Pune", "budget": 5000},
        )
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    dish = await _get_open_dish(client, headers, "Pune")
    qty = (2200 // dish["price_inr"]) + 1
    await client.post("/api/cart/items", headers=headers, json={"dish_id": dish["id"], "quantity": qty})

    prev = (await client.post("/api/orders/preview", headers=headers)).json()
    assert prev["total_inr"] > 2000
    assert prev["high_value_order"] is True
    assert prev["requires_explicit_confirmation"] is True
    assert any(w["code"] == "HIGH_VALUE_ORDER" for w in prev["warnings"])


@pytest.mark.asyncio
async def test_order_simulator_cancel_rules_and_sse_stream(client: AsyncClient) -> None:
    tok = (
        await client.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Chennai", "budget": 2000},
        )
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    dish = await _get_open_dish(client, headers, "Chennai", min_price=150)

    # Order 1: advance full lifecycle -> OUT_FOR_DELIVERY blocks cancel -> DELIVERED
    await client.post("/api/cart/items", headers=headers, json={"dish_id": dish["id"], "quantity": 1})
    p1 = (await client.post("/api/orders/preview", headers=headers)).json()
    o1 = (await client.post("/api/orders", headers=headers, json={"confirmation_id": p1["confirmation_id"]})).json()
    oid1 = o1["id"]

    sf = get_session_factory()
    async with sf() as session:
        await advance_order_once(session, oid1)  # ACCEPTED
        await advance_order_once(session, oid1)  # PREPARING
        await advance_order_once(session, oid1)  # OUT_FOR_DELIVERY

    blocked_cancel = await client.post(f"/api/orders/{oid1}/cancel", headers=headers, json={"reason": "Too late"})
    assert blocked_cancel.status_code == 409
    assert blocked_cancel.json()["detail"]["code"] == "CANCEL_NOT_ALLOWED"

    # Advance via due-order worker with 0-second threshold -> DELIVERED
    advanced = await advance_due_orders(sf, stage_interval_seconds=0.0)
    assert advanced >= 1

    tracked = (await client.get(f"/api/orders/{oid1}", headers=headers)).json()
    assert tracked["status"] == "DELIVERED"
    assert [e["status"] for e in tracked["events"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]

    # SSE replays persisted lifecycle events and ends cleanly on terminal order
    sse = await client.get(f"/api/orders/{oid1}/stream", headers=headers)
    assert sse.status_code == 200
    assert "text/event-stream" in sse.headers["content-type"]
    assert "DELIVERED" in sse.text
    assert "event: stream_end" in sse.text

    # Order 2: cancel allowed during PLACED
    await client.post("/api/cart/items", headers=headers, json={"dish_id": dish["id"], "quantity": 1})
    p2 = (await client.post("/api/orders/preview", headers=headers)).json()
    o2 = (await client.post("/api/orders", headers=headers, json={"confirmation_id": p2["confirmation_id"]})).json()
    cancelled = await client.post(f"/api/orders/{o2['id']}/cancel", headers=headers, json={"reason": "Changed mind"})
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["can_cancel"] is False
