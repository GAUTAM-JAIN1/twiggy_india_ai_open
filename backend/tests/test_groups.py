import pytest
from app.api import picks
from test_genie import account


async def setup(client, budget=600):
    host, _ = await account(client, "veg", budget, ["peanut"])
    friend, _ = await account(client, "veg", 500, [])
    response = await client.post("/api/groups", headers=host, json={
        "restaurant": "R037", "alias": "Gautam", "budget": budget})
    assert response.status_code == 200, response.text
    room = response.json()

    async def do(headers, action, status=200, **args):
        r = await client.post("/api/groups/action", headers=headers, json={
            "code": room["code"], "action": action, **args})
        assert r.status_code == status, r.text
        return r.json()

    return host, friend, room, do


async def test_group_checkout(client):
    host, friend, room, do = await setup(client)
    await do(friend, "view", 403)
    joined = await do(friend, "join", alias="Siya")
    await do(friend, "checkout", 403)
    await do(friend, "set", 409, version=room["version"], dish="D0925", quantity=1)
    a = await do(friend, "set", version=joined["version"], dish="D0925", quantity=1)
    b = await do(host, "set", version=a["version"], dish="D0911", quantity=1)
    assert sum(m["share"] for m in b["members"]) == b["total"]
    assert b["members"][1]["food"] == 170
    assert b["members"][0]["food"] == 136
    await do(host, "checkout", 409, version=b["version"], total=1)
    result = await do(host, "checkout", version=b["version"], total=b["total"])
    assert result["cart"]["total_inr"] == b["total"]
    assert (await client.get("/api/cart", headers=friend)).json()["items"] == []
    await do(host, "checkout", 410, version=b["version"], total=b["total"])
    assert (await do(friend, "view"))["status"] == "transferred"
    preview = (await client.post("/api/orders/preview", headers=host)).json()
    assert preview["total_inr"] == b["total"]
    assert (await client.get("/api/orders", headers=host)).json() == []
    response = await client.post("/api/orders", headers=host, json={"confirmation_id": preview["confirmation_id"]})
    assert response.json()["total_inr"] == b["total"]


async def test_group_rules(client):
    host, friend, room, do = await setup(client, 300)
    joined = await do(friend, "join", alias="Siya")
    for dish, qty in [("D0001", 1), ("D0925", 2)]:
        await do(friend, "set", 409 if qty == 1 else 400, dish=dish, quantity=qty, version=joined["version"])
    a = await do(friend, "set", dish="D0925", quantity=1, version=joined["version"])
    other, _ = await account(client, "veg", 500, ["dairy"])
    await do(other, "join", 409, alias="Ria")
    await do(friend, "close", 403)
    await client.post("/api/cart/items", headers=host, json={"dish_id": "D0911", "quantity": 1})
    await do(host, "checkout", 409, version=a["version"], total=a["total"])
    assert (await do(host, "view"))["total"] == a["total"]
    await do(friend, "leave")
    assert (await do(host, "view"))["total"] == 0
    await do(host, "close")


@pytest.mark.parametrize("weather", [(34, 0), (22, 61), None])
async def test_pick(client, monkeypatch, weather):
    async def fake(*args):
        return weather
    monkeypatch.setattr(picks, "forecast", fake)
    headers, _ = await account(client, "veg", 350, ["peanut"])
    p = (await client.get("/api/pick", headers=headers)).json()
    assert p["total"] <= 350 and p["dish"]["diet_compatible"] and not p["dish"]["allergen_conflicts"]
    assert p["temperature"] == (weather[0] if weather else None)


async def test_expired_invite(client):
    from datetime import timedelta
    from app.db import get_session_factory
    from app.models import GroupCart
    from app.models._types import utc_now

    host, friend, room, do = await setup(client)
    async with get_session_factory()() as db:
        draft = await db.get(GroupCart, room["code"])
        draft.expires = utc_now() - timedelta(seconds=1)
        await db.commit()
    await do(friend, "join", 410, alias="Siya")
    await do(host, "view", 410)


async def test_simultaneous_changes(client):
    import asyncio
    host, friend, room, do = await setup(client)
    joined = await do(friend, "join", alias="Siya")

    async def add(headers):
        return await client.post("/api/groups/action", headers=headers, json={
            "code": room["code"], "version": joined["version"], "action": "set",
            "dish": "D0925", "quantity": 1})
    writes = await asyncio.gather(add(host), add(friend))
    assert sorted(r.status_code for r in writes) == [200, 409]
    assert sum(m["food"] for m in (await do(host, "view"))["members"]) == 170
