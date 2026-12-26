import re

import pytest

from app.services import catalog_actions
from app.services.agent_service import _budget
from app.services.catalog_actions import quantity
from test_genie import account, chat, seed_cart
from test_waiter_fsm import _forbid_llm, _text


@pytest.mark.parametrize("qty, total", [(2, 440), (12, 2142)])
async def test_portions_with_id(client, monkeypatch, qty, total):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 3000, ["peanut"])
    result = await chat(client, headers, f"Urban Co 37 se {qty} Pav Bhaji Combo D0925 add kar do")
    preview = result["preview_card"][0]
    assert preview["items"][0]["quantity"] == qty
    assert preview["total_inr"] == total
    if total > 2000:
        assert "order_placed" not in await chat(client, headers, "yes")


@pytest.mark.parametrize("msg, n", [
    ("Urban Co 37 se do Pav Bhaji Combo D0925 add kar do", 2),
    ("Urban Co 37 se Pav Bhaji Combo D0925 add kar do", 1),
    ("Urban Co 37 se 30 minutes mein", 1), ("Urban Co 37 se 300 tak ka", 1),
    ("Urban Co 37 se 2 plates", 2), ("add 12 Pav Bhaji", 12),
])
def test_counts(msg, n):
    assert quantity(msg) == n


@pytest.mark.parametrize("currency", ["रुपाइए", "रुपए", "रुपये"])
async def test_voice_snack(client, monkeypatch, currency):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 500, ["peanut"])
    msg = f"भाई, भाई, तीन सौ {currency} के अंदर spicy veg snacks दिखाओ."
    assert _budget(msg, 500) == 300
    result = await chat(client, headers, msg)
    assert "Pav Bhaji" in _text(result)
    assert all(int(n) <= 300 for n in re.findall(r"₹(\d+)", _text(result)))
    assert "cart_update" not in result


async def test_stop_then_yes(client, monkeypatch):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client)
    await seed_cart(client, headers)
    await chat(client, headers, "preview my cart")
    res = await chat(client, headers, "nahi, rehne do")
    assert "tool_start" not in res and not res["done"][0]["pending_confirmation_id"]
    orphan = await chat(client, headers, "yes")
    assert "order_placed" not in orphan and "preview" in _text(orphan).lower()


async def test_unclear_rupees(client, monkeypatch):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 500, ["peanut"])
    res = await chat(client, headers, "spicy veg snacks तीन सौ रुपइया के अंदर दिखाओ")
    assert "digits" in _text(res)
    assert "tool_start" not in res


async def test_snack_browse_uses_default_when_no_amount(client, monkeypatch):
    _forbid_llm(monkeypatch)
    headers, _ = await account(client, "veg", 300, ["peanut"])
    result = await chat(client, headers, "spicy veg snacks dikhao")
    assert "Pav Bhaji" in _text(result)
    assert not result.get("cart_update")


async def test_bulk_no_match_explains_budget(client, monkeypatch):
    async def unavailable(*args):
        return "no such biryani"

    monkeypatch.setattr(catalog_actions, "search_phrase", unavailable)
    headers, _ = await account(client, "veg", 400, [])
    result = await chat(client, headers, "order 10 paneer biryanis for the office")
    assert "₹40 each" in _text(result)
    assert "cart_update" not in result
