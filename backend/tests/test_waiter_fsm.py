"""End-to-end tests for the zero-LLM Waiter Consultation FSM."""

from __future__ import annotations

import json
import re

from app.db import get_session_factory
from app.models import Dish
from app.services import llm
from app.services.guardrails import find_allergen_conflicts, is_diet_compatible

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LEAKED_ID_RE = re.compile(r"\([DR]\d{2,6}\)|\b[DR]\d{3,6}\b")


async def _account(client, *, city="Bengaluru", diet="jain", allergens=None, budget=500):
    token = (
        await client.post(
            "/api/eval/token",
            json={
                "city": city,
                "diet": diet,
                "allergens": allergens or [],
                "budget": budget,
            },
        )
    ).json()["token"]
    return {"Authorization": f"Bearer {token}"}


async def _chat(client, headers, message, *, session_id="waiter-test", voice_mode=False):
    resp = await client.post(
        "/api/chat/stream",
        headers=headers,
        json={"message": message, "session_id": session_id, "voice_mode": voice_mode},
    )
    assert resp.status_code == 200
    events: dict[str, list] = {}
    for block in resp.text.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = block.splitlines()
        kind = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.setdefault(kind, []).append(data)
    return events


def _text(events: dict[str, list]) -> str:
    return "".join(tok["text"] for tok in events.get("token", []))


def _forbid_llm(monkeypatch):
    def _boom():
        raise AssertionError("Groq LLM must NOT be called during Waiter Consultation FSM turns")

    monkeypatch.setattr(llm, "connect", _boom)


async def test_full_waiter_consultation_flow_zero_llm_calls(client, test_db_ready, monkeypatch):
    _forbid_llm(monkeypatch)
    headers = await _account(client, city="Bengaluru", diet="jain", allergens=["peanuts"], budget=500)

    # Turn 1: Devanagari open browsing -> Roman Hinglish category question (1 '?')
    e1 = await _chat(client, headers, "बताओ खाने में क्या क्या है?")
    t1 = _text(e1)
    assert t1.count("?") == 1
    assert not _DEVANAGARI_RE.search(t1)
    assert "breakfast" in t1.lower()
    assert "preview_card" not in e1 and "tool_start" not in e1

    # Turn 2: show offers immediately after one category clarification
    e2 = await _chat(client, headers, "breakfast")
    t2 = _text(e2)
    assert t2.count("?") == 1
    assert e2["tool_start"][0]["args"]["meal_category"] == "breakfast"
    assert "₹" in t2 and "preview_card" not in e2

    # Turn 3: optional health refinement updates offers
    e3 = await _chat(client, headers, "healthy")
    t3 = _text(e3)
    assert t3.count("?") == 1
    assert e3["tool_start"][0]["args"]["health_vibe"] == "healthy"
    assert "₹" in t3 and "preview_card" not in e3

    # Turn 4: Spice -> scans whole city, returns 3 safe diverse dishes, 0 IDs
    e4 = await _chat(client, headers, "mild")
    t4 = _text(e4)
    assert not _DEVANAGARI_RE.search(t4)
    assert not _LEAKED_ID_RE.search(t4)
    search_results = [r for r in e4.get("tool_result", []) if r["name"] == "search_restaurants"]
    assert len(search_results) == 1
    rests = search_results[0]["result"]["data"]["restaurants"]
    assert len(rests) >= 1 and all(r["is_open"] for r in rests)
    assert search_results[0]["result"]["data"]["total_restaurants_scanned"] > 1

    # Pagination: "aur dikhao" returns fresh dishes without overlapping Turn 4
    e4b = await _chat(client, headers, "aur dikhao")
    t4b = _text(e4b)
    assert not _LEAKED_ID_RE.search(t4b)
    assert t4b != t4

    # Turn 5: Ordinal pick -> add_to_cart + preview_order, NO order_placed yet
    e5 = await _chat(client, headers, "pehle wala kar do")
    tool_names = [t["name"] for t in e5.get("tool_start", [])]
    assert "add_to_cart" in tool_names
    assert "preview_order" in tool_names
    assert "place_order" not in tool_names
    assert "order_placed" not in e5
    assert len(e5.get("preview_card", [])) == 1
    preview = e5["preview_card"][0]
    assert preview["total_inr"] <= 500
    async with get_session_factory()() as db:
        for item in preview["items"]:
            dish = await db.get(Dish, item["dish_id"])
            assert dish is not None
            assert is_diet_compatible("jain", dish.diet_type, dish.is_jain_friendly)
            assert not find_allergen_conflicts(["peanuts"], dish.allergens)

    # Turn 6: Explicit confirm -> places order
    e6 = await _chat(client, headers, "haan confirm kar do")
    assert len(e6.get("order_placed", [])) == 1


async def test_smart_slot_skipping_healthy_dessert_one_turn(client, test_db_ready, monkeypatch):
    _forbid_llm(monkeypatch)
    headers = await _account(client, city="Bengaluru", diet="veg", allergens=[], budget=600)

    e = await _chat(client, headers, "koi healthy dessert batao", session_id="skip-slots")
    reply = _text(e)
    assert not _DEVANAGARI_RE.search(reply)
    assert not _LEAKED_ID_RE.search(reply)
    search_results = [r for r in e.get("tool_result", []) if r["name"] == "search_restaurants"]
    assert len(search_results) == 1
    assert len(search_results[0]["result"]["data"]["restaurants"]) >= 1
    assert "preview_card" not in e and "order_placed" not in e


async def test_fuzzy_match_ordinal_qty_complaint_and_side_question(client, test_db_ready, monkeypatch):
    from app.services.waiter_fsm import _extract_order_quantity, _match_offered_dish
    from ml.nlu_model import parse_utterance

    # Ordinal + quantity parsing
    assert _extract_order_quantity("doosra wala do kar do") == 2
    assert _extract_order_quantity("two of the first one") == 2
    assert _extract_order_quantity("pehle wala kar do") == 1

    # Fuzzy STT matching against offered dishes
    offered = [
        {"dish_id": "D1", "name": "Rava Upma (Regular)", "restaurant_name": "Tiffin Hub"},
        {"dish_id": "D2", "name": "Kheer (Large)", "restaurant_name": "Sweet Spot"},
        {"dish_id": "D3", "name": "Chaat Hub Special", "restaurant_name": "Chaat One"},
    ]
    assert _match_offered_dish(offered, "Rava Opma", parse_utterance("Rava Opma"))["dish_id"] == "D1"
    assert _match_offered_dish(offered, "Khir", parse_utterance("Khir"))["dish_id"] == "D2"

    # End-to-end: complaint & side question preserve consultation, beverage relaxes honestly
    _forbid_llm(monkeypatch)
    headers = await _account(client, city="Bengaluru", diet="veg", allergens=[], budget=600)

    e1 = await _chat(client, headers, "peene ka kuch thanda batao", session_id="hardening-fsm")
    assert "healthy" in _text(e1).lower()
    e2 = await _chat(client, headers, "healthy", session_id="hardening-fsm")
    assert "beverage" in _text(e2).lower()  # Honest relaxation notice when catalog lacks beverages

    e_side = await _chat(client, headers, "mera budget kya hai", session_id="hardening-fsm")
    assert "600" in _text(e_side)

    e_complaint = await _chat(
        client, headers, "paneer butter masala hi, aur kuch nahi?", session_id="hardening-fsm"
    )
    assert "preview_card" not in e_complaint
    assert "add_to_cart" not in [t["name"] for t in e_complaint.get("tool_start", [])]

    e_excl = await _chat(client, headers, "paneer mat dikhana", session_id="hardening-fsm")
    assert "paneer" not in _text(e_excl).lower()
    assert "preview_card" not in e_excl


async def test_cart_aware_consultation_prefers_active_cart_restaurant(client, test_db_ready, monkeypatch):
    _forbid_llm(monkeypatch)
    headers = await _account(client, city="Delhi", diet="veg", allergens=[], budget=900)
    dishes = (await client.get("/api/dishes/search?only_open=true&diet=veg", headers=headers)).json()
    from app.models import User
    from ml.recommender import CityDishRecommender
    me = (await client.get("/api/auth/me", headers=headers)).json()
    async with get_session_factory()() as db:
        u = await db.get(User, me["id"])
        rec = await CityDishRecommender().recommend(
            db, u, meal_category="dinner", health_vibe="healthy", spice_pref="mild", budget_inr=450, top_k=5
        )
    assert rec.exact_matches
    starter = {"id": rec.exact_matches[0].dish_id, "restaurant_id": rec.exact_matches[0].restaurant_id}
    r = await client.post("/api/cart/items", headers=headers, json={"dish_id": starter["id"], "quantity": 1})
    assert r.status_code == 200

    e = await _chat(client, headers, "koi healthy mild dinner batao", session_id="cart-aware")
    sr = next(x for x in e.get("tool_result", []) if x["name"] == "search_restaurants")
    assert sr["args"]["prefer_restaurant_id"] == starter["restaurant_id"]
    assert any(rest["id"] == starter["restaurant_id"] for rest in sr["result"]["data"]["restaurants"])


async def test_multi_item_pick_same_and_cross_restaurant_plus_mic_check(client, test_db_ready, monkeypatch):
    import asyncio
    from sqlalchemy import select
    from app.models import ChatSession
    from app.services.chat_state import begin_turn, finish_turn

    _forbid_llm(monkeypatch)
    headers = await _account(client, city="Bengaluru", diet="veg", allergens=[], budget=1200)
    dishes = (await client.get("/api/dishes/search?only_open=true&diet=veg", headers=headers)).json()

    # Pick 2 dishes from the SAME restaurant and 1 from a DIFFERENT restaurant.
    by_rest: dict[str, list[dict]] = {}
    for d in dishes:
        if d["price_inr"] <= 250:
            by_rest.setdefault(d["restaurant_id"], []).append(d)
    rest_a, rest_b = [rid for rid, items in by_rest.items() if len(items) >= 2][:2]
    d1, d2 = by_rest[rest_a][0], by_rest[rest_a][1]
    d3 = by_rest[rest_b][0]

    # Seed an active consultation via Turn 1, then inject controlled offered_dishes.
    await _chat(client, headers, "kuch khana hai", session_id="multi-pick")
    me = (await client.get("/api/auth/me", headers=headers)).json()
    uid = me["id"]

    # Mic-check noise during active consultation gently re-prompts current stage with 0 Groq calls.
    e_noise = await _chat(client, headers, "Hello? Hello?", session_id="multi-pick")
    assert "?" in _text(e_noise)
    assert "breakfast" in _text(e_noise).lower()

    # Cross-restaurant multi-pick: warm single-restaurant explanation, no cart mutation.
    async with get_session_factory()() as db:
        cs = (await db.scalars(select(ChatSession).where(ChatSession.user_id == uid, ChatSession.session_id == "multi-pick"))).one()
        cs.pending = {
            "hinglish": True,
            "consultation": {
                "stage": "offered",
                "meal_category": "lunch",
                "health_vibe": "balanced",
                "spice_pref": "medium",
                "query": "",
                "budget_inr": 1200,
                "shown_dish_ids": [d1["id"], d2["id"], d3["id"]],
                "shown_canonical_names": [],
                "exclude_terms": [],
                "offered_dishes": [
                    {"dish_id": d1["id"], "id": d1["id"], "name": d1["name"], "restaurant_id": d1["restaurant_id"], "restaurant_name": d1["restaurant_name"], "price_inr": d1["price_inr"], "delivered_total_inr": d1["price_inr"] + 50, "eta_mins": d1["eta_mins"], "spice_level": d1["spice_level"], "diet_type": d1["diet_type"], "is_jain_friendly": d1["is_jain_friendly"]},
                    {"dish_id": d2["id"], "id": d2["id"], "name": d2["name"], "restaurant_id": d2["restaurant_id"], "restaurant_name": d2["restaurant_name"], "price_inr": d2["price_inr"], "delivered_total_inr": d2["price_inr"] + 50, "eta_mins": d2["eta_mins"], "spice_level": d2["spice_level"], "diet_type": d2["diet_type"], "is_jain_friendly": d2["is_jain_friendly"]},
                    {"dish_id": d3["id"], "id": d3["id"], "name": d3["name"], "restaurant_id": d3["restaurant_id"], "restaurant_name": d3["restaurant_name"], "price_inr": d3["price_inr"], "delivered_total_inr": d3["price_inr"] + 50, "eta_mins": d3["eta_mins"], "spice_level": d3["spice_level"], "diet_type": d3["diet_type"], "is_jain_friendly": d3["is_jain_friendly"]},
                ],
                "hinglish": True,
            },
        }
        await db.commit()

    e_cross = await _chat(client, headers, "pehla aur teesra dono", session_id="multi-pick")
    assert "restaurant" in _text(e_cross).lower()
    assert "add_to_cart" not in [t["name"] for t in e_cross.get("tool_start", [])]

    # Same-restaurant multi-pick: adds both items and runs ONE preview_order.
    e_same = await _chat(client, headers, "pehla aur doosra dono", session_id="multi-pick")
    tools = [t["name"] for t in e_same.get("tool_start", [])]
    assert tools.count("add_to_cart") == 1
    assert len(e_same["preview_card"][0]["items"]) == 2
    assert tools.count("preview_order") == 1
    assert len(e_same.get("preview_card", [])) == 1

    # Barge-in turn_id lock retry: succeeds when previous turn finishes within ~150ms.
    first_state = await begin_turn(uid, "barge-race")
    assert first_state is not None

    async def _release():
        await asyncio.sleep(0.12)
        await finish_turn(first_state, "old", "old reply", None)

    releaser = asyncio.create_task(_release())
    second_state = await begin_turn(uid, "barge-race")
    await releaser
    assert second_state is not None
    await finish_turn(second_state, "new", "new reply", None)


async def test_devanagari_transliteration_and_cross_restaurant_multipick(client, test_db_ready, monkeypatch):
    import re
    from sqlalchemy import select
    from app.models import ChatSession
    from ml.text_normalizer import romanize_devanagari, transliterate_devanagari

    # Pure-Python Unicode Devanagari transliterator eliminates all Devanagari script.
    for sample in ("पनीर बटर मसाला", "इडली सांभर", "तड़का कैफे 73", "हाँजी, कुल ₹449 बन रहा है।"):
        latin = transliterate_devanagari(sample)
        assert not re.search(r"[\u0900-\u097f]", latin), latin
        rom = romanize_devanagari(sample)
        assert not re.search(r"[\u0900-\u097f]", rom), rom
    assert "₹449" in romanize_devanagari("हाँजी, कुल ₹449 बन रहा है।")

    # Multi-pick written in Devanagari dish names resolves offered dishes across restaurants (0 Groq calls).
    _forbid_llm(monkeypatch)
    headers = await _account(client, city="Bengaluru", diet="veg", allergens=[], budget=1200)
    await _chat(client, headers, "kuch khana hai", session_id="deva-multi")
    uid = (await client.get("/api/auth/me", headers=headers)).json()["id"]

    async with get_session_factory()() as db:
        cs = (await db.scalars(select(ChatSession).where(ChatSession.user_id == uid, ChatSession.session_id == "deva-multi"))).one()
        cs.pending = {
            "hinglish": True,
            "consultation": {
                "stage": "offered",
                "meal_category": "dinner",
                "health_vibe": "balanced",
                "spice_pref": "medium",
                "query": "",
                "budget_inr": 1200,
                "shown_dish_ids": ["D_IDLI", "D_PANEER"],
                "shown_canonical_names": [],
                "exclude_terms": [],
                "offered_dishes": [
                    {
                        "dish_id": "D_IDLI", "id": "D_IDLI", "name": "Idli Sambar",
                        "restaurant_id": "R_ONE", "restaurant_name": "South Hub 1",
                        "price_inr": 120, "delivered_total_inr": 160, "eta_mins": 25,
                        "spice_level": "mild", "diet_type": "veg", "is_jain_friendly": False,
                    },
                    {
                        "dish_id": "D_PANEER", "id": "D_PANEER", "name": "Paneer Butter Masala",
                        "restaurant_id": "R_TWO", "restaurant_name": "Tadka Cafe 73",
                        "price_inr": 260, "delivered_total_inr": 310, "eta_mins": 30,
                        "spice_level": "medium", "diet_type": "veg", "is_jain_friendly": False,
                    },
                ],
                "hinglish": True,
            },
        }
        await db.commit()

    e_deva = await _chat(client, headers, "इडली सांभर और पनीर बटर मसाला दोनों", session_id="deva-multi")
    reply = _text(e_deva)
    assert "ek hi restaurant" in reply.lower()
    assert not re.search(r"[\u0900-\u097f]", reply)
    assert "add_to_cart" not in [t["name"] for t in e_deva.get("tool_start", [])]
