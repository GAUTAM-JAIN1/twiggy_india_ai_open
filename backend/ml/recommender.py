"""City-wide guardrail-first multi-factor semantic dish recommender."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Dish, Restaurant, User
from app.normalization import city_key
from app.services.commerce_service import (
    calculate_eta_mins,
    compute_order_totals,
    haversine_km,
)
from app.services.guardrails import find_allergen_conflicts, is_diet_compatible
from ml.dish_tagger import DishFeatures, tag_dish

_SPICE_ORDER: dict[str, int] = {"mild": 0, "medium": 1, "spicy": 2, "extra_spicy": 3}
_SPICE_IGNORED_CATEGORIES = {"dessert", "beverage"}
_VARIANT_SUFFIX_RE = re.compile(
    r"\s*\((?:regular|large|small|medium|special|half|full|mini|family|combo)\)\s*$",
    re.IGNORECASE,
)


def canonical_dish_name(name: str) -> str:
    """Strip trailing size/variant qualifiers so duplicate dish variants deduplicate cleanly."""
    cleaned = name.strip()
    while True:
        updated = _VARIANT_SUFFIX_RE.sub("", cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    return " ".join(cleaned.lower().split())


@dataclass(frozen=True)
class RecommendedDish:
    dish_id: str
    name: str
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    price_inr: int
    delivered_total_inr: int
    eta_mins: int
    spice_level: str
    rating: float
    categories: list[str]
    health_vibe: str
    health_score: float
    score: float
    why_matched: list[str]


@dataclass(frozen=True)
class RecommendationResult:
    dishes: list[RecommendedDish]
    total_safe_dishes: int
    total_restaurants_scanned: int
    relaxed_filters: list[str]
    exact_matches: list[RecommendedDish] = field(default_factory=list)
    relaxed_alternatives: list[RecommendedDish] = field(default_factory=list)


@dataclass(frozen=True)
class _Candidate:
    dish: Dish
    restaurant: Restaurant
    features: DishFeatures
    delivered_total_inr: int
    eta_mins: int


def _clean_opt(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip().lower()
    return None if not cleaned or cleaned == "none" else cleaned


def select_diverse_top_k(
    ranked: list[RecommendedDish],
    *,
    top_k: int = 3,
    exclude_dish_ids: set[str] | None = None,
    exclude_canonical_names: set[str] | None = None,
    prefer_restaurant_id: str | None = None,
) -> list[RecommendedDish]:
    """Select top_k dishes enforcing distinct canonical names and distinct restaurants."""
    excluded = exclude_dish_ids or set()
    excluded_canon = {canonical_dish_name(n) for n in (exclude_canonical_names or set())}
    pool = [
        item for item in ranked
        if item.dish_id not in excluded
        and canonical_dish_name(item.name) not in excluded_canon
    ]
    picked: list[RecommendedDish] = []
    seen_rests: set[str] = set()
    seen_canon: set[str] = set()
    seen_dishes: set[str] = set()

    # If the user already has an active cart, prioritize safe add-ons from that restaurant first.
    if prefer_restaurant_id:
        for item in pool:
            if item.restaurant_id != prefer_restaurant_id:
                continue
            cname = canonical_dish_name(item.name)
            if cname in seen_canon:
                continue
            picked.append(item)
            seen_rests.add(item.restaurant_id)
            seen_canon.add(cname)
            seen_dishes.add(item.dish_id)
            if len(picked) >= top_k:
                return picked

    # Pass 1: strictly distinct restaurant_id AND distinct canonical_dish_name.
    for item in pool:
        cname = canonical_dish_name(item.name)
        if item.restaurant_id in seen_rests or cname in seen_canon:
            continue
        picked.append(item)
        seen_rests.add(item.restaurant_id)
        seen_canon.add(cname)
        seen_dishes.add(item.dish_id)
        if len(picked) >= top_k:
            return picked

    # Pass 2: allow repeating restaurant only if needed, still keeping distinct canonical names.
    for item in pool:
        cname = canonical_dish_name(item.name)
        if item.dish_id in seen_dishes or cname in seen_canon:
            continue
        picked.append(item)
        seen_canon.add(cname)
        seen_dishes.add(item.dish_id)
        if len(picked) >= top_k:
            return picked

    # Never duplicate a canonical dish name (e.g. "Special" + "Large") just to pad top_k.
    return picked


def _spice_match_score(requested: str, actual: str) -> float:
    req_idx = _SPICE_ORDER.get(requested)
    act_idx = _SPICE_ORDER.get(actual)
    if req_idx is None or act_idx is None:
        return 0.0
    diff = abs(req_idx - act_idx)
    if diff == 0:
        return 1.0
    if diff == 1:
        return 0.45
    return 0.0


class CityDishRecommender:
    """Scans all open restaurants in user.city, filters deterministically, then ranks."""

    async def recommend(
        self,
        session: AsyncSession,
        user: User,
        *,
        meal_category: str | None = None,
        health_vibe: str | None = None,
        spice_pref: str | None = None,
        query: str | None = None,
        budget_inr: int | None = None,
        max_eta_mins: int | None = None,
        exclude_dish_ids: Iterable[str] | None = None,
        exclude_canonical_names: Iterable[str] | None = None,
        exclude_terms: Iterable[str] | None = None,
        exclude_spice_levels: Iterable[str] | None = None,
        prefer_restaurant_id: str | None = None,
        restaurant_id: str | None = None,
        require_spice: bool = False,
        top_k: int = 3,
    ) -> RecommendationResult:
        req_cat = _clean_opt(meal_category)
        req_health = _clean_opt(health_vibe)
        req_spice = _clean_opt(spice_pref)
        if req_cat in _SPICE_IGNORED_CATEGORIES:
            req_spice = None
        req_query = (query or "").strip()
        effective_budget = int(budget_inr) if budget_inr is not None else int(user.default_budget)
        excluded = set(exclude_dish_ids or ())
        excluded_canon = {canonical_dish_name(n) for n in (exclude_canonical_names or ())}
        excluded_spice = {s.strip().lower() for s in (exclude_spice_levels or ()) if s and s.strip()}
        excluded_terms = {t.strip().lower() for t in (exclude_terms or ()) if t and t.strip()}
        exclude_re = (
            re.compile(r"\b(?:" + "|".join(re.escape(t) for t in sorted(excluded_terms)) + r")\b", re.IGNORECASE)
            if excluded_terms
            else None
        )

        # Single batched query for all open restaurants and their dishes in user's city.
        conditions = [
            func.lower(Restaurant.city) == city_key(user.city),
            Restaurant.is_open.is_(True),
        ]
        if restaurant_id:
            conditions.append(Restaurant.id == restaurant_id)
        stmt = (
            select(Restaurant)
            .where(*conditions)
            .options(selectinload(Restaurant.dishes))
        )
        restaurants = list((await session.scalars(stmt)).unique().all())
        total_restaurants = len(restaurants)

        # Deterministic safety guardrail filter before any ML tagging or scoring.
        candidates: list[_Candidate] = []
        for rest in restaurants:
            dist_km = haversine_km(user.lat, user.lng, rest.lat, rest.lng)
            for dish in rest.dishes:
                if not dish.is_available:
                    continue
                if not is_diet_compatible(user.diet, dish.diet_type, dish.is_jain_friendly):
                    continue
                if find_allergen_conflicts(user.allergens or [], dish.allergens or []):
                    continue
                if exclude_re and exclude_re.search(f"{dish.name} {dish.cuisine} {dish.description}"):
                    continue
                if excluded_spice and dish.spice_level in excluded_spice:
                    continue
                eta_mins = calculate_eta_mins(
                    dish.prep_time_mins, user.lat, user.lng, rest.lat, rest.lng
                )
                if max_eta_mins is not None and eta_mins > max_eta_mins:
                    continue
                _, _, delivered_total = compute_order_totals(dish.price_inr, dist_km)
                if delivered_total > effective_budget:
                    continue
                features = tag_dish(
                    name=dish.name,
                    cuisine=dish.cuisine,
                    description=dish.description,
                    spice_level=dish.spice_level,
                    spice_score=dish.spice_score,
                    price_inr=dish.price_inr,
                    prep_time_mins=dish.prep_time_mins,
                )
                # Pagination and relaxed ranking must never undo these constraints.
                if req_cat == "snacks" and (
                    "snacks" not in features.categories
                    or "dessert" in features.categories
                    or "beverage" in features.categories
                ):
                    continue
                if (require_spice or req_cat == "snacks") and req_spice and dish.spice_level != req_spice:
                    continue
                candidates.append(
                    _Candidate(
                        dish=dish,
                        restaurant=rest,
                        features=features,
                        delivered_total_inr=delivered_total,
                        eta_mins=eta_mins,
                    )
                )

        total_safe = len(candidates)
        if not candidates:
            return RecommendationResult(
                dishes=[],
                total_safe_dishes=0,
                total_restaurants_scanned=total_restaurants,
                relaxed_filters=[],
            )

        # Semantic similarity via fast in-memory TF-IDF only when a query string is provided.
        if req_query:
            corpus = [c.features.search_text for c in candidates]
            vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            matrix = vectorizer.fit_transform(corpus)
            q_vec = vectorizer.transform([req_query])
            sims = cosine_similarity(matrix, q_vec).ravel()
        else:
            sims = np.zeros(len(candidates), dtype=float)

        # Compute dynamic weights over active signals so final score stays interpretable in [0, 1].
        w_cat = 0.38 if req_cat else 0.0
        w_health = 0.24 if req_health else 0.0
        w_spice = 0.20 if req_spice else 0.0
        w_sim = 0.28 if req_query else 0.0
        w_qual = 0.20
        weight_sum = w_cat + w_health + w_spice + w_sim + w_qual

        def _score_candidate(idx: int, cand: _Candidate) -> RecommendedDish:
            why: list[str] = []
            cat_s = 0.0
            if req_cat and req_cat in cand.features.categories:
                cat_s = 1.0
                why.append(req_cat)

            health_s = 0.0
            if req_health:
                if cand.features.health_vibe == req_health:
                    health_s = 1.0
                    why.append(req_health)
                elif req_health == "healthy" and cand.features.health_vibe == "balanced":
                    health_s = 0.45

            spice_s = 0.0
            if req_spice:
                spice_s = _spice_match_score(req_spice, cand.dish.spice_level)
                if spice_s == 1.0:
                    why.append(req_spice)
                elif spice_s > 0.0:
                    why.append(f"near_{req_spice}")

            sim_s = float(sims[idx])
            if req_query and sim_s > 0.12:
                why.append("query_match")

            rating_norm = max(0.0, min(1.0, (cand.dish.rating + cand.restaurant.rating) / 10.0))
            eta_norm = max(0.0, 1.0 - (cand.eta_mins / 90.0))
            qual_s = 0.65 * rating_norm + 0.35 * eta_norm

            raw_score = (
                w_cat * cat_s
                + w_health * health_s
                + w_spice * spice_s
                + w_sim * sim_s
                + w_qual * qual_s
            )
            final_score = round(raw_score / weight_sum, 4)
            if not why:
                why.append("top_rated_safe")

            return RecommendedDish(
                dish_id=cand.dish.id,
                name=cand.dish.name,
                restaurant_id=cand.restaurant.id,
                restaurant_name=cand.restaurant.name,
                cuisine=cand.dish.cuisine,
                price_inr=cand.dish.price_inr,
                delivered_total_inr=cand.delivered_total_inr,
                eta_mins=cand.eta_mins,
                spice_level=cand.dish.spice_level,
                rating=cand.dish.rating,
                categories=sorted(cand.features.categories),
                health_vibe=cand.features.health_vibe,
                health_score=cand.features.health_score,
                score=final_score,
                why_matched=why,
            )

        def _sort_scored(items: list[RecommendedDish]) -> list[RecommendedDish]:
            return sorted(
                items,
                key=lambda item: (
                    -item.score,
                    -item.rating,
                    item.eta_mins,
                    item.delivered_total_inr,
                    item.dish_id,
                ),
            )

        def _pick(items: list[RecommendedDish]) -> list[RecommendedDish]:
            return select_diverse_top_k(
                _sort_scored(items),
                top_k=top_k,
                exclude_dish_ids=excluded,
                exclude_canonical_names=excluded_canon,
                prefer_restaurant_id=prefer_restaurant_id,
            )

        all_scored = [_score_candidate(idx, cand) for idx, cand in enumerate(candidates)]

        def _matches_cat(item: RecommendedDish) -> bool:
            return not req_cat or req_cat in item.categories

        def _matches_health(item: RecommendedDish) -> bool:
            return not req_health or item.health_vibe == req_health

        def _matches_spice(item: RecommendedDish) -> bool:
            return not req_spice or item.spice_level == req_spice

        def _not_opposite_vibe(item: RecommendedDish) -> bool:
            if req_health == "healthy":
                return item.health_vibe != "cheat_meal"
            if req_health == "cheat_meal":
                return item.health_vibe != "healthy"
            return True

        # Exact matches satisfy ALL requested filters. NEVER pad exact matches with opposite-vibe dishes!
        exact_pool = [item for item in all_scored if _matches_cat(item) and _matches_health(item) and _matches_spice(item)]
        exact_selected = _pick(exact_pool)

        if exact_selected:
            return RecommendationResult(
                dishes=exact_selected,
                total_safe_dishes=total_safe,
                total_restaurants_scanned=total_restaurants,
                relaxed_filters=[],
                exact_matches=exact_selected,
                relaxed_alternatives=[],
            )

        # If exact_pool had matches but all were already excluded via pagination, return empty cleanly.
        if exact_pool:
            return RecommendationResult(
                dishes=[],
                total_safe_dishes=total_safe,
                total_restaurants_scanned=total_restaurants,
                relaxed_filters=[],
                exact_matches=[],
                relaxed_alternatives=[],
            )

        # No exact matches exist anywhere in scope -> step-wise, non-contradictory relaxation.
        relaxed: list[str] = []
        alternatives: list[RecommendedDish] = []

        # Step 1: relax spice_pref first (keeping meal_category and health_vibe strictly intact).
        if req_spice:
            pool_no_spice = [item for item in all_scored if _matches_cat(item) and _matches_health(item)]
            alternatives = _pick(pool_no_spice)
            if alternatives:
                relaxed.append(f"spice_pref:{req_spice}")

        # Step 2: relax meal_category (keeping health_vibe strictly intact, never mixing opposite vibe).
        if not alternatives and req_cat:
            pool_no_cat = [item for item in all_scored if _matches_health(item) and _matches_spice(item)]
            if not pool_no_cat and req_spice:
                pool_no_cat = [item for item in all_scored if _matches_health(item)]
                relaxed.append(f"spice_pref:{req_spice}")
            alternatives = _pick(pool_no_cat)
            if alternatives:
                relaxed.append(f"meal_category:{req_cat}")

        # Step 3: relax health_vibe ONLY to non-opposite ("balanced") items if still empty.
        if not alternatives and req_health:
            if req_cat and not any(f"meal_category:{req_cat}" == f for f in relaxed):
                relaxed.append(f"meal_category:{req_cat}")
            if req_spice and not any(f"spice_pref:{req_spice}" == f for f in relaxed):
                relaxed.append(f"spice_pref:{req_spice}")
            balanced_pool = [item for item in all_scored if item.health_vibe == "balanced" and _not_opposite_vibe(item)]
            alternatives = _pick(balanced_pool)
            if alternatives:
                relaxed.append(f"health_vibe:{req_health}")

        # Step 4: if still empty and no health_vibe was violated yet, use remaining non-contradictory dishes.
        if not alternatives:
            non_contra = [item for item in all_scored if _not_opposite_vibe(item)]
            alternatives = _pick(non_contra)
            if alternatives:
                if req_cat and f"meal_category:{req_cat}" not in relaxed:
                    relaxed.append(f"meal_category:{req_cat}")
                if req_health and f"health_vibe:{req_health}" not in relaxed:
                    relaxed.append(f"health_vibe:{req_health}")
                if req_spice and f"spice_pref:{req_spice}" not in relaxed:
                    relaxed.append(f"spice_pref:{req_spice}")

        return RecommendationResult(
            dishes=alternatives,
            total_safe_dishes=total_safe,
            total_restaurants_scanned=total_restaurants,
            relaxed_filters=relaxed,
            exact_matches=[],
            relaxed_alternatives=alternatives,
        )
