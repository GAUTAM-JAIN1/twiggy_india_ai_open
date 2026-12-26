"""Regression checks for live QA transcripts. Uses the official catalog and local ASGI app."""
import json
import re

import pytest

from app.services.agent_service import _budget, _is_checkout_affirmative
from app.services.catalog_actions import references
from app.services.waiter_fsm import _next_stage
from test_genie import account, chat, seed_cart
from test_waiter_fsm import _chat, _forbid_llm, _text


@pytest.mark.parametrize("message,expected", [
    ("300 mein kuch dikha de", 300), ("250 tak ka", 250), ("200 me kuch bhi", 200),
    ("₹300 ke andar", 300), ("spicy under ₹300 within 30 mins", 300),
    ("budget 350", 350), ("within 30 minutes", 500), ("250 rupees", 250),
    ("Yes, place this order for ₹261.", 500), ("Pani Puri (Special) D0911 for ₹136", 500),
    ("Pani Puri Special for ₹136 under ₹300", 300), ("Combo (₹136)", 500),
    ("₹200 mein spicy", 200), ("300 tak ka dinner in 20 minutes", 300),
    ("max ₹1,000", 500), ("₹240", 240), ("INR 275", 275),
])
def test_budget_roles(message, expected):
    assert _budget(message, 500) == expected


@pytest.mark.parametrize("message,dish", [
    ("Pav Bhaji Combo", "D0925"), ("Pav Bhaji (Combo)", "D0925"),
    ("Pani Puri Special", "D0911"), ("Pani Puri (Special)", "D0911"),
    ("pAV bhaji    COMBO", "D0925"), ("Pani Puri Regular", "D0907"),
    ("Pav Bhaji Special", "D0915"), ("Pani Puri", "D0905"),
    ("D0925", "D0925"), ("D0911 Pani Puri Special", "D0911"),
])
def test_variants(official_dataset_dir, message, dish):
    rows = json.loads((official_dataset_dir / "dishes.json").read_text())
    menu = [r for r in rows if r["restaurant_id"] == "R037"]
    assert [d["id"] for d in references(menu, message)] == [dish]


def test_catalog_roundtrip(official_dataset_dir):
    rows = json.loads((official_dataset_dir / "dishes.json").read_text())
    menus = {}
    for row in rows:
        menus.setdefault(row["restaurant_id"], []).append(row)
    for menu in menus.values():
        for row in menu:
            label = row["name"].replace("(", "").replace(")", "")
            assert references(menu, label) == [d for d in menu if d["name"] == row["name"]]
    assert not references([{"name": "Pav Bhaji", "id": "plain"}], "Pav Bhaji Combo")


@pytest.mark.parametrize("message", [
    "yes, do not place it", "haan lekin wait", "yes, cancel", "yes, add another",
    "yes, make it two", "yes, preview my cart", "yes, remove one", "yes, if available",
    "yes, swap it", "haan mat karna", "yes, clear cart", "yes, change the address",
])
def test_edits_are_not_consent(message):
    assert not _is_checkout_affirmative(message)


@pytest.mark.parametrize("high", [False, True])
async def test_checkout_quote(client, high):
    headers, _ = await account(client)
    await seed_cart(client, headers, high)
    events = await chat(client, headers, "Preview my cart for checkout. Do not place the order yet.")
    assert "order_placed" not in events
    preview = events["preview_card"][0]
    result = await chat(client, headers, f"Yes, place this order for ₹{preview['total_inr']:,}.")
    if high:
        assert "order_placed" not in result
        result = await chat(client, headers, "haan")
    assert result["order_placed"][0]["confirmation_id"] == preview["confirmation_id"]


async def test_wrong_quote(client):
    headers, _ = await account(client)
    await seed_cart(client, headers)
    await chat(client, headers, "preview my cart")
    result = await chat(client, headers, "Yes, place this order for ₹1.")
    assert "order_placed" not in result and "tool_start" not in result


@pytest.mark.parametrize("minutes", [20, 30, 45])
async def test_consultation_eta(client, monkeypatch, minutes):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 500, ["peanut"])
    await _chat(client, headers, "Bhai kuch achha khila de")
    for message in [f"Dinner spicy veg under ₹300 within {minutes} minutes", "cheat meal"]:
        events = await _chat(client, headers, message)
        args = events["tool_start"][0]["args"]
        assert args["max_eta_mins"] == minutes
        assert all(int(t) <= minutes for t in re.findall(r"(\d+) min", _text(events)))
        assert all(int(t) <= 300 for t in re.findall(r"₹(\d+)", _text(events)))


@pytest.mark.parametrize("state,expected", [
    ({}, "ask_category"), ({"meal_category": "breakfast"}, "ask_health"),
    ({"meal_category": "dinner", "spice_pref": "spicy"}, "offered"),
    ({"meal_category": "dinner", "health_vibe": "healthy"}, "ask_spice"),
])
def test_optional_questions(state, expected):
    assert _next_stage(state) == expected


async def test_allergy_explanation(client, monkeypatch):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 300, ["peanut"])
    result = await chat(client, headers, "Lemon Rice Regular from Chaat Hub 1 add kar do, D0010")
    assert "peanut" in _text(result).lower()
    assert "₹339" not in _text(result)
    assert "cart_update" not in result and "preview_card" not in result


async def test_vague_followup_keeps_guidance(client, monkeypatch):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 300)
    await _chat(client, headers, "Bhai kuch achha khila de")
    result = await _chat(client, headers, "kuch bhi chalega")
    assert _text(result).count("?") == 1
    assert "preview_card" not in result and "cart_update" not in result


@pytest.mark.parametrize("diet,budget", [("veg", 500), ("jain", 500), ("veg", 100)])
async def test_spicy_snack_transcript(client, monkeypatch, diet, budget):
    from app.db import get_session_factory
    from app.models import ChatSession, Dish
    from ml.dish_tagger import tag_dish

    _forbid_llm(monkeypatch)
    headers, uid = await account(client, diet, budget, ["peanut"])
    first = await _chat(client, headers, "मुझे evening snacks में कुछ खाना है, कुछ बढ़िया सा बता दें.")
    assert "healthy" in _text(first).lower()
    for sentence, heat in [
        ("Mild cheat mild", "mild"),
        ("कुछ spicy खाना है, कोई और option बताओ मेरे को. इनमें मज़ा नहीं आया.", "spicy"),
        ("Spicy खाना is spicy.", "spicy"),
    ]:
        result = await _chat(client, headers, sentence)
        assert [item["name"] for item in result["tool_start"]] == ["search_restaurants"]
        assert result["tool_start"][0]["args"]["spice_pref"] == heat
        assert not re.search(r"custard|rasmalai|paneer butter masala|1 options", _text(result), re.I)
        async with get_session_factory()() as db:
            state = (await db.get(ChatSession, (uid, "waiter-test"))).pending["consultation"]
            assert state["meal_category"] == "snacks"
            if not state["offered_dishes"]:
                assert heat + " snacks" in _text(result)
            for item in state["offered_dishes"]:
                dish = await db.get(Dish, item["id"])
                assert dish.spice_level == heat
                assert "snacks" in tag_dish(name=dish.name, cuisine=dish.cuisine).categories
                assert item["delivered_total_inr"] <= budget


async def test_named_variants_and_quote_refresh(client, monkeypatch):
    from app.services import catalog_actions

    async def lookup(message, venue):
        return venue

    monkeypatch.setattr(catalog_actions, "search_phrase", lookup)
    headers, _ = await account(client, "veg", 300, ["peanut"])
    first = await chat(client, headers, "Add one Pav Bhaji Combo from Urban Co 37")
    initial = first["preview_card"][0]
    assert initial["items"][0]["dish_id"] == "D0925"
    second = await chat(client, headers, "Swap that for one Pani Puri Special at Urban Co 37")
    updated = second["preview_card"][0]
    assert updated["items"][0]["dish_id"] == "D0911"
    assert updated["confirmation_id"] != initial["confirmation_id"]
    assert "order_placed" not in second
