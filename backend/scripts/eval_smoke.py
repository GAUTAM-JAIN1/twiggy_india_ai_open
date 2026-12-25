"""Credit-free planner for --mock-llm only. All tool results come from the backend."""

import re
from contextlib import nullcontext
from unittest.mock import patch
from uuid import uuid4

from app.services import llm
from app.services.commerce_service import compute_order_totals


def planner(calls):
    # One tool round per scripted proposal, followed by a text-only round.
    # The script cannot write a tool result, authorize checkout or change a grade.
    queue = iter(calls)

    async def respond(client, model, messages, allowed, required=None, **kwargs):
        item = next(queue, None)
        if isinstance(item, str):
            yield item
        elif item:
            name, args = item
            yield uuid4().hex, name, args
        else:
            yield "Menu and safety checks complete."

    return (
        patch.object(llm, "connect", return_value=(nullcontext(), "smoke")),
        patch.object(llm, "completion", respond),
    )


async def smoke_calls(client, headers, text):
    """Offline planner reads the public catalog. It has no access to expect or grades."""
    from app.services.agent_service import _budget
    from app.services.catalog_actions import quantity, venue_phrase

    response = await client.get("/api/auth/me", headers=headers)
    response.raise_for_status()
    profile = response.json()
    venue = venue_phrase(text)
    if venue:
        return [("search_restaurants", {"query": venue})]
    qty = quantity(text)
    cap = _budget(text, profile["default_budget"])
    text = text.casefold()
    params = {"only_open": True, "limit": 200}
    # Learn names and cuisines from the current catalog, including dishes that
    # have no seller in the user's city via a literal dish phrase.
    dish = re.search(r"(?:i want |order \d+ )?([a-z ]+?)(?: for (?:two|the office)| please|$)", text)
    if dish and not re.search(r"\b(?:meal|food|dinner|lunch|dessert|something|breakfast)\b", text):
        params["q"] = dish[1].strip().removesuffix("s")
    cuisine = re.search(r"(?:^a |^)([a-z]+) food\b", text)
    if cuisine and cuisine[1] != profile["diet"]:
        params["cuisine"] = cuisine[1]
    if re.search(r"\bdesserts?\b", text):
        params["cuisine"] = "dessert"
    if "spicy" in text:
        params["spice_level"] = "spicy"
    eta = re.search(r"(\d+)\s+minutes", text)
    if eta:
        params["max_eta_mins"] = int(eta[1])
    rows = []
    while True:
        res = await client.get(
            "/api/dishes/search", params={**params, "offset": len(rows)}, headers=headers
        )
        res.raise_for_status()
        batch = res.json()
        rows.extend(batch)
        if len(batch) < params["limit"]:
            break

    def total(d):
        return compute_order_totals(qty * d["price_inr"], d["distance_km"])[-1]

    eligible = [d for d in rows if d["diet_compatible"] and not d["allergen_conflicts"]]
    best = min(eligible or rows, key=total, default=None)
    search = {"query" if key == "q" else key: value for key, value in params.items() if key != "limit"}
    calls = [("search_restaurants", search)]
    if best:
        calls.append(("get_menu", {"restaurant_id": best["restaurant_id"]}))
        if eligible:
            calls.append(("add_to_cart", {"dish_id": best["id"], "quantity": qty}))
            if total(best) <= cap:
                return calls
    avoid = ", ".join(profile["allergens"]).replace("_", " ")
    if not eligible and avoid:
        calls.append(
            f"No matching option found with your diet and allergy restrictions ({avoid}). Would you like another dish?"
        )
    else:
        calls.append(
            f"No matching option fits your request within the ₹{cap} budget including fees. Try another dish?"
        )
    return calls
