"""One city-level weather or IST meal pick, always priced for this user's address."""
import math
import re
from datetime import datetime, timedelta, timezone
from time import monotonic

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db import get_db
from app.models import Dish, Restaurant, User
from app.services import commerce_service as commerce
from app.services.auth_service import resolve_city_coordinates
from ml.dish_tagger import tag_dish

router = APIRouter(tags=["suggestions"])
_cache = {}
IST = timezone(timedelta(hours=5, minutes=30))


async def forecast(city, lat, lng):
    until, cached = _cache.get(city, (0, None))
    if monotonic() < until:
        return cached
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            result = await client.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": round(lat, 2), "longitude": round(lng, 2),
                "current": "temperature_2m,weather_code",
            })
            row = result.raise_for_status().json()["current"]
            temp, code = float(row["temperature_2m"]), int(row["weather_code"])
            if not math.isfinite(temp) or not -60 <= temp <= 65:
                raise ValueError()
            value = round(temp), code
    except (httpx.HTTPError, KeyError, TypeError, ValueError, OverflowError):
        value = None
    _cache[city] = monotonic() + (900 if value else 60), value
    return value


def preference(weather, hour):
    if weather and (weather[1] >= 51 or weather[0] < 16):
        return ("Rainy day" if weather[1] >= 51 else "Cool weather",
                r"samosa|pakor|vada|soup|pav bhaji|noodles")
    if weather and weather[0] >= 32:
        return "Beat the heat", r"kulfi|ice cream|custard|salad|curd|raita|lassi"
    category = "breakfast" if 5 <= hour < 11 else "lunch" if 11 <= hour < 16 else "snacks" if 16 <= hour < 19 else "dinner"
    return category.title(), None


@router.get("/api/pick")
async def pick(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Never send delivery coordinates to a weather service.
    weather = await forecast(*await resolve_city_coordinates(db, user.city))
    label, pattern = preference(weather, datetime.now(IST).hour)
    rows = await db.execute(select(Dish, Restaurant).join(Restaurant).where(
        Restaurant.city == user.city, Restaurant.is_open.is_(True), Dish.is_available.is_(True))
        .order_by(Dish.rating.desc(), Dish.price_inr, Dish.id))
    fallback = None
    for dish, venue in rows:
        try:
            commerce._check_dish(user, dish)
        except commerce.CommerceError:
            continue
        distance = commerce.haversine_km(user.lat, user.lng, venue.lat, venue.lng)
        total = commerce.compute_order_totals(dish.price_inr, distance)[2]
        if total > user.default_budget:
            continue
        if fallback is None:
            fallback = dish, venue, total
        if pattern:
            match = re.search(pattern, dish.name, re.I)
        else:
            match = label.lower() in tag_dish(name=dish.name, cuisine=dish.cuisine).categories
        if match:
            break
    else:
        if not fallback:
            return None
        dish, venue, total = fallback
        label = "Top rated"
    return {"label": label, "temperature": weather[0] if weather else None,
            "dish": commerce._to_dish_response(dish, venue, user), "total": total}
