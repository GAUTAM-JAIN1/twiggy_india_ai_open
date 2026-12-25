"""Internal LLM-only tool schemas and execution helpers.

These tools are exposed strictly to Genie's orchestrator LLM loop — they do NOT
modify /mcp or its 8 official MCP tools.
"""

from __future__ import annotations

import difflib
from typing import Any

from sqlalchemy import func, select

from app.db import get_session_factory
from app.models import Restaurant, User
from app.normalization import city_key
from app.services import catalog_actions as catalog
from app.services import commerce_service
from ml.recommender import CityDishRecommender
from ml.text_normalizer import normalize_text

INTERNAL_TOOL_NAMES = {"recommend_dishes", "remove_cart_item", "clear_cart"}

RECOMMEND_DISHES_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "recommend_dishes",
        "description": (
            "Search and rank safe, open, available, diet- and allergen-compatible dishes across "
            "the user's entire city (or scoped to a single restaurant_name) respecting remaining budget. "
            "Preferred for meal-category queries like breakfast, lunch, snacks, dessert, beverage, or comparisons."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "meal_category": {
                    "type": "string",
                    "enum": ["breakfast", "lunch", "dinner", "starter", "snacks", "dessert", "beverage"],
                },
                "health_vibe": {
                    "type": "string",
                    "enum": ["healthy", "cheat_meal", "balanced"],
                },
                "spice_pref": {
                    "type": "string",
                    "enum": ["mild", "medium", "spicy", "extra_spicy"],
                },
                "query": {"type": "string"},
                "restaurant_name": {"type": "string"},
                "exclude_terms": {"type": "array", "items": {"type": "string"}},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 6},
            },
        },
    },
}

REMOVE_CART_ITEM_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "remove_cart_item",
        "description": "Remove one item from the user's cart by dish_id or dish_name. Use only on explicit user request.",
        "parameters": {
            "type": "object",
            "properties": {
                "dish_id": {"type": "string"},
                "dish_name": {"type": "string"},
            },
        },
    },
}

CLEAR_CART_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "clear_cart",
        "description": "Clear all items from the user's cart. Use only when the user explicitly asks to empty/clear/replace the cart.",
        "parameters": {"type": "object", "properties": {}},
    },
}

_recommender = CityDishRecommender()


def schemas_for_turn(*, allow_cart_mutations: bool) -> list[dict[str, Any]]:
    schemas = [RECOMMEND_DISHES_SCHEMA]
    if allow_cart_mutations:
        schemas.extend([REMOVE_CART_ITEM_SCHEMA, CLEAR_CART_SCHEMA])
    return schemas


async def _resolve_restaurant_id(session, city: str, raw_name: str) -> tuple[Restaurant | None, str | None]:
    norm_target = normalize_text(raw_name)
    if not norm_target:
        return None, None
    rows = list(
        (
            await session.scalars(
                select(Restaurant).where(func.lower(Restaurant.city) == city_key(city))
            )
        ).all()
    )
    exact = [r for r in rows if normalize_text(r.name) == norm_target]
    if len(exact) == 1:
        return exact[0], None
    partial = [r for r in rows if norm_target in normalize_text(r.name)]
    if len(partial) == 1:
        return partial[0], None
    if not partial:
        scored = sorted(
            ((difflib.SequenceMatcher(None, norm_target, normalize_text(r.name)).ratio(), r) for r in rows),
            key=lambda x: -x[0],
        )
        if scored and scored[0][0] >= 0.72:
            return scored[0][1], None
        return None, f"Restaurant '{raw_name}' was not found in {city}."
    # Prefer exact prefix match if shortest.
    partial.sort(key=lambda r: len(r.name))
    return partial[0], None


async def run_recommend_dishes(user: User, args: dict[str, Any], budget_inr: int) -> dict[str, Any]:
    """Run CityDishRecommender safely against the real DB."""
    if not isinstance(args, dict):
        return {"ok": False, "error": {"code": "INVALID_ARGUMENTS", "message": "Expected a JSON object."}}

    raw_rest = str(args.get("restaurant_name") or "").strip()
    raw_query = str(args.get("query") or "").strip()
    if raw_query:
        raw_query = catalog.food_filter(raw_query)

    meal_cat = args.get("meal_category") or None
    health = args.get("health_vibe") or None
    if health == "balanced":
        health = None
    spice = args.get("spice_pref") or None
    excl_raw = args.get("exclude_terms")
    excl_terms = [str(x).strip() for x in excl_raw if str(x).strip()] if isinstance(excl_raw, list) else []
    top_k = args.get("top_k", 4)
    try:
        top_k = max(1, min(6, int(top_k)))
    except (TypeError, ValueError):
        top_k = 4

    async with get_session_factory()() as db:
        db_user = await db.get(User, user.id) or user
        cart = await commerce_service.get_cart_view(db, db_user)
        remaining = max(0, int(budget_inr) - cart.total_inr) if cart.items else int(budget_inr)
        prefer_rest_id = cart.restaurant_id if cart.items else None

        scoped_rest: Restaurant | None = None
        if raw_rest:
            scoped_rest, err = await _resolve_restaurant_id(db, db_user.city, raw_rest)
            if err:
                return {"ok": False, "error": {"code": "NOT_FOUND", "message": err}}
            if scoped_rest and not scoped_rest.is_open:
                return {
                    "ok": True,
                    "data": {
                        "restaurant": {"id": scoped_rest.id, "name": scoped_rest.name, "city": scoped_rest.city, "is_open": False},
                        "dishes": [],
                        "total_safe_dishes": 0,
                        "total_restaurants_scanned": 1,
                        "relaxed_filters": [],
                        "note": f"{scoped_rest.name} is currently closed.",
                    },
                }

        res = await _recommender.recommend(
            db,
            db_user,
            meal_category=meal_cat,
            health_vibe=health,
            spice_pref=spice,
            query=raw_query or None,
            budget_inr=remaining,
            exclude_terms=excl_terms or None,
            prefer_restaurant_id=prefer_rest_id if not scoped_rest else None,
            restaurant_id=scoped_rest.id if scoped_rest else None,
            top_k=top_k,
        )

    def _serialize(items):
        return [
            {
                "id": d.dish_id,
                "dish_id": d.dish_id,
                "name": d.name,
                "restaurant_id": d.restaurant_id,
                "restaurant_name": d.restaurant_name,
                "cuisine": d.cuisine,
                "price_inr": d.price_inr,
                "unit_price_inr": d.price_inr,
                "delivered_total_inr": d.delivered_total_inr,
                "eta_mins": d.eta_mins,
                "spice_level": d.spice_level,
                "rating": d.rating,
                "categories": d.categories,
                "meal_categories": d.categories,
                "health_vibe": d.health_vibe,
                "diet_type": user.diet,
                "is_jain_friendly": user.diet == "jain",
                "is_available": True,
                "diet_compatible": True,
                "allergen_conflicts": [],
                "why_matched": d.why_matched,
            }
            for d in items
        ]

    exact_out = _serialize(res.exact_matches)
    relaxed_out = _serialize(res.relaxed_alternatives)
    dishes_out = exact_out if exact_out else relaxed_out

    data: dict[str, Any] = {
        "dishes": dishes_out,
        "exact_matches": exact_out,
        "relaxed_alternatives": relaxed_out,
        "remaining_budget_inr": remaining,
        "total_safe_dishes": res.total_safe_dishes,
        "total_restaurants_scanned": res.total_restaurants_scanned,
        "relaxed_filters": res.relaxed_filters,
    }
    if res.relaxed_filters:
        labels = [item.partition(":")[2] or item for item in res.relaxed_filters]
        joined = ", ".join(labels)
        scope = scoped_rest.name if scoped_rest else db_user.city
        actual_spices = sorted({d["spice_level"] for d in relaxed_out}) if relaxed_out else []
        actual_vibes = sorted({d["health_vibe"] for d in relaxed_out}) if relaxed_out else []
        avail_bits = []
        if any(f.startswith("spice_pref:") for f in res.relaxed_filters) and actual_spices:
            avail_bits.append(f"spice: {'/'.join(actual_spices)}")
        if any(f.startswith("health_vibe:") for f in res.relaxed_filters) and actual_vibes:
            avail_bits.append(f"vibe: {'/'.join(actual_vibes)}")
        avail_note = f" Available instead: {', '.join(avail_bits)}." if avail_bits else ""
        data["relaxation_notice"] = (
            f"{scope} has no exact {joined} items matching your profile; showing closest non-contradictory safe dishes instead."
            f"{avail_note} Do NOT describe these fallback dishes as {joined}."
        )
    if scoped_rest:
        data["restaurant"] = {
            "id": scoped_rest.id,
            "name": scoped_rest.name,
            "city": scoped_rest.city,
            "is_open": scoped_rest.is_open,
        }
    return {"ok": True, "data": data}


async def run_remove_cart_item(user: User, args: dict[str, Any]) -> dict[str, Any]:
    dish_id = str(args.get("dish_id") or "").strip()
    dish_name = str(args.get("dish_name") or "").strip()
    async with get_session_factory()() as db:
        db_user = await db.get(User, user.id) or user
        cart = await commerce_service.get_cart_view(db, db_user)
        if not cart.items:
            return {"ok": False, "error": {"code": "EMPTY_CART", "message": "Cart is already empty."}}
        target = None
        if dish_id:
            target = next((i for i in cart.items if i.dish_id == dish_id), None)
        if target is None and dish_name:
            cart_dicts = [i.model_dump(mode="json") for i in cart.items]
            hits = catalog.references(cart_dicts, dish_name) or [
                i for i in cart_dicts if catalog.mentioned(i["name"], dish_name)
            ]
            if len(hits) == 1:
                target = next((i for i in cart.items if i.dish_id == hits[0]["dish_id"]), None)
        if target is None:
            return {
                "ok": False,
                "error": {"code": "NOT_FOUND", "message": "Could not match a unique item in the cart."},
            }
        if len(cart.items) == 1:
            updated = await commerce_service.clear_cart(db, db_user)
        else:
            updated = await commerce_service.update_cart_item(db, db_user, target.dish_id, 0)
    return {"ok": True, "data": updated.model_dump(mode="json")}


async def run_clear_cart(user: User) -> dict[str, Any]:
    async with get_session_factory()() as db:
        db_user = await db.get(User, user.id) or user
        empty = await commerce_service.clear_cart(db, db_user)
    return {"ok": True, "data": empty.model_dump(mode="json")}
