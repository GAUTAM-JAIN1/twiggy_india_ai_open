import httpx
from app.api import picks
from test_genie import account, chat


async def test_usual_after_new_allergy(client):
    headers, _ = await account(client, "veg", 600, [])
    added = await client.post("/api/cart/items", headers=headers, json={"dish_id": "D0925", "quantity": 1})
    assert added.is_success
    preview = (await client.post("/api/orders/preview", headers=headers)).json()
    placed = await client.post("/api/orders", headers=headers, json={"confirmation_id": preview["confirmation_id"]})
    assert placed.status_code == 201
    assert "usual from" in (await chat(client, headers, "order me dinner"))["token"][0]["text"]
    changed = await client.patch("/api/auth/me", headers=headers, json={"allergens": ["dairy"]})
    assert changed.is_success
    reply = await chat(client, headers, "yes")
    assert "preview_card" not in reply and "order_placed" not in reply
    assert not (await client.get("/api/cart", headers=headers)).json()["items"]


async def test_weather_timeout_uses_local_pick(client, monkeypatch):
    calls = []

    async def timeout(*args, **kwargs):
        calls.append(kwargs["params"])
        raise httpx.ReadTimeout("offline")

    headers, _ = await account(client, "veg", 600, [])
    monkeypatch.setattr(picks, "_cache", {})
    monkeypatch.setattr(httpx.AsyncClient, "get", timeout)
    for _ in range(2):
        response = await client.request("GET", "/api/pick", headers=headers)
        assert response.json()["temperature"] is None
        assert response.json()["total"] <= 600
    assert len(calls) == 1
