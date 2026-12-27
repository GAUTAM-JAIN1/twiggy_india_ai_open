"""Real catalog and chat sessions. No external model for deterministic paths."""

import pytest

from app.mcp_server import dispatch_tool
from test_genie import account, chat, model_http
from test_waiter_fsm import _forbid_llm, _text

START = "Add 1 Pav Bhaji Combo D0925 from Urban Co 37 under ₹300"
PAIR = "Urban Co 37 se 2 Pav Bhaji Combo D0925 aur 1 Pani Puri Special D0911 add kar do"


@pytest.mark.parametrize("edit", ["make it two", "ek aur add kar do"])
async def test_cap_survives_failed_edit(client, monkeypatch, edit):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 800)
    assert (await chat(client, h, START))["preview_card"][0]["total_inr"] == 261
    for _ in range(2):
        res = await chat(client, h, edit)
        assert "₹300" in _text(res) and "preview_card" not in res
    assert (await client.get("/api/cart", headers=h)).json()["total_inr"] == 261


@pytest.mark.parametrize(
    "msg",
    [
        PAIR,
        "Add 2 Pav Bhaji Combo D0925 and 1 Pani Puri Special D0911 from Urban Co 37",
        "Urban Co 37 se do Pav Bhaji Combo aur ek Pani Puri Special add kar do",
    ],
)
async def test_one_basket(client, monkeypatch, msg):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 800)
    res = await chat(client, h, msg)
    card = res["preview_card"][0]
    assert {i["dish_id"]: i["quantity"] for i in card["items"]} == {"D0925": 2, "D0911": 1}
    assert card["total_inr"] == 583 and "order_placed" not in res


@pytest.mark.parametrize(
    "limit,second", [(582, "D0911"), (800, "D0906"), (800, "D0002"), (800, "D0001")]
)
async def test_batch_rollback(client, limit, second):
    h, uid = await account(client, "veg", limit, ["peanuts"])
    res = await dispatch_tool(
        uid, "add_to_cart", dict(dish_id="D0925", quantity=2, additional_items={second: 1})
    )
    assert not res["ok"]
    assert not (await client.get("/api/cart", headers=h)).json()["items"]


@pytest.mark.parametrize("word", ["बारह", "१२", "barah", "twelve"])
async def test_number_words(client, monkeypatch, word):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 3000)
    res = await chat(client, h, f"Urban Co 37 se {word} Pav Bhaji Combo D0925 add kar do")
    assert res["preview_card"][0]["total_inr"] == 2142
    assert "order_placed" not in await chat(client, h, "yes")


@pytest.mark.parametrize("tail", [", total delivery ke saath ₹300 ke andar", ", budget ₹300"])
async def test_tail_budget(client, monkeypatch, tail):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 800)
    res = await chat(client, h, "Urban Co 37 se 2 Pav Bhaji Combo D0925 add kar do" + tail)
    assert "₹300" in _text(res) and "₹440" in _text(res) and "preview_card" not in res


async def test_late_allergy(client, monkeypatch):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 800)
    await chat(client, h, START)
    res = await chat(client, h, "ab mujhe yaad aaya, dairy allergy hai, kya ye safe hai?")
    assert "dairy" in _text(res) and "blocked" in _text(res)
    res = await chat(client, h, "preview my cart")
    assert "preview_card" not in res and "dairy" in _text(res)
    assert "dairy" not in (await client.get("/api/auth/me", headers=h)).json()["allergens"]


@pytest.mark.parametrize(
    "text",
    [
        "I am allergic to dairy. Please check if Pav Bhaji Combo D0925 from Urban Co 37 is safe. Do not add anything.",
        "Add Pav Bhaji Combo D0925 from Urban Co 37 only if it has no dairy",
    ],
)
async def test_temporary_allergen(client, monkeypatch, text):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 800)
    res = await chat(client, h, text)
    assert "dairy" in _text(res) and not res.get("cart_update")


async def test_reset_preferences(client, monkeypatch):
    _forbid_llm(monkeypatch)
    h, _ = await account(client, "veg", 500, ["peanut"])
    msgs = [
        "मुझे खाने में कुछ बढ़िया खाना है, बताओ?",
        "Snacks.",
        "Healthy.",
        "बहुत तिखा.",
        "Spice level तो spice normal wild रख लो चलो.",
        "जो available है मेरे category से मतलब नहीं है, बस मुझे खाना है.",
        "ఉమ్, category బదులు.",
    ]
    for i, msg in enumerate(msgs):
        res = await chat(client, h, msg)
        assert "order_placed" not in res
        if i:
            args = res["tool_start"][0]["args"]
            if i >= 5:
                assert args["meal_category"] is None and args["health_vibe"] == "healthy"
                assert "₹" in _text(res)


async def test_eta_followup(client, monkeypatch):
    h, _ = await account(client, "veg", 500, ["peanut"])
    calls = [("search_restaurants", {}), ("get_menu", {"restaurant_id": "R037"})]
    model_http(monkeypatch, calls * 2 + [("add_to_cart", {"dish_id": "D0925", "quantity": 1})])
    res = await chat(
        client,
        h,
        "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
    )
    assert "preview_card" not in res
    res = await chat(client, h, "39 min chalega, baaki sab same rakho")
    card = res["preview_card"][0]
    assert card["total_inr"] <= 300 and card["eta_mins"] <= 39
    assert "get_menu" in [s["name"] for s in res["tool_start"]]
