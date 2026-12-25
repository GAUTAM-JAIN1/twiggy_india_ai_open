"""Integration tests for the city-wide dish feature tagger and semantic recommender."""

from __future__ import annotations

import time

from sqlalchemy import select

from app.db import get_session_factory
from app.models import Dish, Restaurant, User
from app.services.guardrails import find_allergen_conflicts, is_diet_compatible
from ml.dish_tagger import tag_dish
from ml.recommender import CityDishRecommender, canonical_dish_name


async def _create_eval_user(client, *, city="Bengaluru", diet="jain", allergens=None, budget=500) -> User:
    resp = await client.post(
        "/api/eval/token",
        json={
            "city": city,
            "diet": diet,
            "allergens": allergens or [],
            "budget": budget,
        },
    )
    assert resp.status_code == 200
    token = resp.json()["token"]
    me = (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})).json()
    async with get_session_factory()() as db:
        user = await db.get(User, me["id"])
        assert user is not None
        return user


def test_dish_tagger_features():
    idli = tag_dish(name="Steamed Idli Sambar", cuisine="South Indian", spice_level="mild", spice_score=1)
    assert "breakfast" in idli.categories
    assert idli.health_vibe == "healthy"
    assert idli.health_score >= 0.62

    jamun = tag_dish(name="Gulab Jamun", cuisine="Desserts", spice_level="mild", spice_score=0)
    assert "dessert" in jamun.categories
    assert "lunch" not in jamun.categories
    assert jamun.health_vibe == "cheat_meal"

    lassi = tag_dish(name="Sweet Mango Lassi", cuisine="Beverages", spice_level="mild", spice_score=0)
    assert "beverage" in lassi.categories
    assert "dinner" not in lassi.categories

    dhokla = tag_dish(name="Steamed Khaman Dhokla", cuisine="Gujarati", spice_level="mild", spice_score=1)
    assert "breakfast" in dhokla.categories and "snacks" in dhokla.categories
    assert dhokla.health_vibe == "healthy"

    tiramisu = tag_dish(name="Classic Tiramisu", cuisine="Italian Desserts", spice_level="mild", spice_score=0)
    assert "dessert" in tiramisu.categories
    assert tiramisu.health_vibe == "cheat_meal"

    sol_kadhi = tag_dish(name="Sol Kadhi", cuisine="Coastal", spice_level="mild", spice_score=1)
    assert "beverage" in sol_kadhi.categories
    assert sol_kadhi.health_vibe == "healthy"


async def test_recommender_enforces_guardrails_diversity_and_pagination(client, test_db_ready):
    user = await _create_eval_user(client, city="Bengaluru", diet="jain", allergens=["peanuts"], budget=500)
    recommender = CityDishRecommender()

    async with get_session_factory()() as db:
        open_rests = (
            await db.scalars(
                select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
            )
        ).all()

        t0 = time.perf_counter()
        res1 = await recommender.recommend(
            db,
            user,
            meal_category="breakfast",
            health_vibe="healthy",
            spice_pref="mild",
            top_k=3,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000

        assert res1.total_restaurants_scanned == len(open_rests)
        assert res1.total_restaurants_scanned > 1
        assert len(res1.dishes) >= 2
        assert elapsed_ms < 150.0, f"Full city scan took too long: {elapsed_ms:.1f}ms"

        # Verify strictly exact matches (no opposite-vibe/mismatched padding) and max restaurant/canonical diversity.
        assert all(
            d.health_vibe == "healthy" and d.spice_level == "mild" and "breakfast" in d.categories
            for d in res1.dishes
        )
        assert len({canonical_dish_name(d.name) for d in res1.dishes}) == len(res1.dishes)
        assert len({d.restaurant_id for d in res1.dishes}) == len(res1.dishes)

        # Verify EVERY returned dish passes diet, allergen, and delivered-budget guardrails.
        for rec in res1.dishes:
            assert rec.delivered_total_inr <= 500
            dish = await db.get(Dish, rec.dish_id)
            assert dish is not None and dish.is_available
            assert is_diet_compatible("jain", dish.diet_type, dish.is_jain_friendly)
            assert not find_allergen_conflicts(["peanuts"], dish.allergens)

        # Pagination: excluding first 3 returns fresh dishes with zero overlap.
        first_ids = {d.dish_id for d in res1.dishes}
        res2 = await recommender.recommend(
            db,
            user,
            meal_category="breakfast",
            health_vibe="healthy",
            spice_pref="mild",
            exclude_dish_ids=first_ids,
            top_k=3,
        )
        second_ids = {d.dish_id for d in res2.dishes}
        assert second_ids
        assert not (first_ids & second_ids)


async def test_recommender_dessert_and_beverage_ignore_spice(client, test_db_ready):
    user = await _create_eval_user(client, city="Bengaluru", diet="veg", allergens=[], budget=600)
    recommender = CityDishRecommender()

    async with get_session_factory()() as db:
        dessert_res = await recommender.recommend(
            db,
            user,
            meal_category="dessert",
            spice_pref="extra_spicy",
            top_k=3,
        )
        assert dessert_res.dishes
        assert all("dessert" in d.categories for d in dessert_res.dishes)
        assert not any(f.startswith("spice_pref:") for f in dessert_res.relaxed_filters)

        bev_res = await recommender.recommend(
            db,
            user,
            meal_category="beverage",
            spice_pref="spicy",
            top_k=3,
        )
        assert bev_res.dishes
        assert not any(f.startswith("spice_pref:") for f in bev_res.relaxed_filters)
        # Official dataset has no beverage category dishes, so relaxation is reported honestly.
        if not any("beverage" in d.categories for d in bev_res.dishes):
            assert "meal_category:beverage" in bev_res.relaxed_filters


async def test_recommender_semantic_query_latency(client, test_db_ready):
    user = await _create_eval_user(client, city="Delhi", diet="nonveg", allergens=[], budget=700)
    recommender = CityDishRecommender()

    async with get_session_factory()() as db:
        t0 = time.perf_counter()
        res = await recommender.recommend(
            db,
            user,
            query="creamy paneer butter masala",
            top_k=3,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert res.dishes
        assert elapsed_ms < 150.0, f"Semantic city scan took too long: {elapsed_ms:.1f}ms"
        assert any("paneer" in d.name.lower() for d in res.dishes)


async def test_canonical_dedup_exclusions_and_preferred_restaurant(client, test_db_ready):
    assert canonical_dish_name("Paneer Butter Masala (Large)") == "paneer butter masala"
    assert canonical_dish_name("Gulab Jamun (Combo)") == "gulab jamun"
    assert canonical_dish_name("Masala Dosa (Special) (Regular)") == "masala dosa"

    user = await _create_eval_user(client, city="Delhi", diet="veg", allergens=[], budget=800)
    recommender = CityDishRecommender()

    async with get_session_factory()() as db:
        res = await recommender.recommend(
            db,
            user,
            health_vibe="cheat_meal",
            exclude_terms={"paneer"},
            top_k=3,
        )
        assert len(res.dishes) == 3
        assert all("paneer" not in d.name.lower() for d in res.dishes)
        canon_names = [canonical_dish_name(d.name) for d in res.dishes]
        assert len(set(canon_names)) == len(canon_names)
        assert len({d.restaurant_id for d in res.dishes}) == 3

        pref_rest = res.dishes[0].restaurant_id
        addon = await recommender.recommend(
            db,
            user,
            prefer_restaurant_id=pref_rest,
            top_k=3,
        )
        assert addon.dishes
        assert addon.dishes[0].restaurant_id == pref_rest


async def test_no_opposite_vibe_padding_and_spicy_cheat_relaxation(client, test_db_ready):
    from app.models import Dish, Restaurant
    from app.services.internal_tools import run_recommend_dishes

    # Seed a narrow city with 1 healthy dish and 2 cheat_meal dishes (only medium spice)
    # to prove ZERO opposite-vibe padding and accurate spice relaxation notice.
    async with get_session_factory()() as db:
        db.add(
            Restaurant(
                id="strict_r1", name="Strict Kitchen 1", city="StrictCity", area="Center",
                lat=12.9716, lng=77.5946, price_band=2, cuisines=["North Indian"],
                rating=4.5, is_open=True, open_hours="09:00-23:00", description="Test kitchen",
            )
        )
        db.add_all([
            Dish(
                id="sc_h1", restaurant_id="strict_r1", name="Steamed Moong Idli", description="Light steamed",
                cuisine="South Indian", diet_type="jain", is_jain_friendly=True,
                spice_level="mild", spice_score=1, allergens=[], price_inr=120,
                prep_time_mins=12, rating=4.6, is_available=True,
            ),
            Dish(
                id="sc_c1", restaurant_id="strict_r1", name="Paneer Butter Masala", description="Rich creamy butter",
                cuisine="North Indian", diet_type="jain", is_jain_friendly=True,
                spice_level="medium", spice_score=2, allergens=[], price_inr=220,
                prep_time_mins=18, rating=4.7, is_available=True,
            ),
            Dish(
                id="sc_c2", restaurant_id="strict_r1", name="Cheese Garlic Naan Combo", description="Crispy loaded cheese",
                cuisine="North Indian", diet_type="jain", is_jain_friendly=True,
                spice_level="medium", spice_score=2, allergens=[], price_inr=240,
                prep_time_mins=18, rating=4.5, is_available=True,
            ),
        ])
        await db.commit()

    from app.models import User
    user = User(
        id="strict_u1", email="strict@test.com", name="Strict", password_hash="x",
        city="StrictCity", lat=12.9716, lng=77.5946, diet="jain", allergens=["peanuts"],
        default_budget=500, is_eval_user=True,
    )
    async with get_session_factory()() as db:
        db.add(user)
        await db.commit()
        await db.refresh(user)

    recommender = CityDishRecommender()
    async with get_session_factory()() as db:
        healthy_res = await recommender.recommend(db, user, health_vibe="healthy", top_k=3)
        # MUST return ONLY the 1 genuine healthy dish — NEVER pad with cheat_meal Paneer Butter Masala!
        assert len(healthy_res.exact_matches) == 1
        assert healthy_res.exact_matches[0].dish_id == "sc_h1"
        assert healthy_res.relaxed_alternatives == []
        assert all(d.health_vibe == "healthy" for d in healthy_res.dishes)

        cheat_res = await recommender.recommend(
            db, user, meal_category="dinner", health_vibe="cheat_meal", spice_pref="spicy", top_k=3
        )
        assert cheat_res.exact_matches == []
        assert "spice_pref:spicy" in cheat_res.relaxed_filters
        assert cheat_res.relaxed_alternatives
        assert all(d.health_vibe == "cheat_meal" for d in cheat_res.relaxed_alternatives)

    tool_res = await run_recommend_dishes(
        user, {"meal_category": "dinner", "health_vibe": "cheat_meal", "spice_pref": "spicy"}, 500
    )
    assert tool_res["ok"] is True
    data = tool_res["data"]
    assert data["exact_matches"] == []
    assert "spice_pref:spicy" in data["relaxed_filters"]
    assert "medium" in data["relaxation_notice"].lower()
    assert "spicy" in data["relaxation_notice"].lower()
    assert all(d["health_vibe"] == "cheat_meal" for d in data["relaxed_alternatives"])
