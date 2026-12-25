#!/usr/bin/env python3
"""Idempotent PostgreSQL dataset seeder for Twiggy Genie.

Usage:
  python backend/scripts/seed.py --reset
  python backend/scripts/seed.py --restaurants data/official/restaurants.csv --dishes data/official/dishes.csv
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Ensure `app` package is importable when executed directly from repo root
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.data_loader import (
    load_dishes,
    load_restaurants,
    validate_referential_integrity,
)
from app.db import dispose_engine, get_session_factory, init_db
from app.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderEvent,
    Restaurant,
)
from app.services.guardrails import detect_prompt_injection
from sqlalchemy import delete, inspect, select, text


async def seed_database(
    restaurants_path: Path,
    dishes_path: Path,
    reset: bool = False,
) -> tuple[int, int]:
    restaurants = load_restaurants(restaurants_path)
    dishes = load_dishes(dishes_path, restaurants)
    validate_referential_integrity(restaurants, dishes)

    await init_db()
    session_factory = get_session_factory()

    async with session_factory() as session:
        # create_all does not extend existing databases. These nullable columns
        # preserve the official numeric values on both PostgreSQL and SQLite.
        conn = await session.connection()
        for table, field in (("restaurants", "price_band"), ("dishes", "spice_score")):
            columns = await conn.run_sync(lambda c, t=table: inspect(c).get_columns(t))
            if field not in {col["name"] for col in columns}:
                await session.execute(text(f"ALTER TABLE {table} ADD COLUMN {field} INTEGER"))
        if reset:
            # Clear dependent commerce tables in FK order before replacing catalog
            await session.execute(delete(OrderEvent))
            await session.execute(delete(Order))
            await session.execute(delete(OrderConfirmation))
            await session.execute(delete(CartItem))
            await session.execute(delete(Cart))
            await session.execute(delete(Dish))
            await session.execute(delete(Restaurant))

        existing_rests = {r.id: r for r in (await session.execute(select(Restaurant))).scalars().all()}
        for rec in restaurants:
            data = rec.model_dump()
            if rec.id in existing_rests:
                obj = existing_rests[rec.id]
                for k, v in data.items():
                    setattr(obj, k, v)
            else:
                session.add(Restaurant(**data))
        await session.flush()

        existing_dishes = {d.id: d for d in (await session.execute(select(Dish))).scalars().all()}
        for rec in dishes:
            data = rec.model_dump()
            if rec.id in existing_dishes:
                obj = existing_dishes[rec.id]
                for k, v in data.items():
                    setattr(obj, k, v)
            else:
                session.add(Dish(**data))

        await session.flush()
        if reset:
            for model, records in ((Restaurant, restaurants), (Dish, dishes)):
                stored = (await session.execute(select(model.id, model.description))).all()
                if dict(stored) != {rec.id: rec.description for rec in records}:
                    raise ValueError(
                        f"{model.__name__} IDs or raw descriptions changed during ingestion"
                    )
        await session.commit()

    return len(restaurants), len(dishes)


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Seed Twiggy Genie database from JSON or CSV.")
    parser.add_argument("--reset", action="store_true", help="Wipe and reload catalog tables.")
    parser.add_argument(
        "--restaurants",
        type=Path,
        default=settings.resolved_restaurants_path(),
        help="Path to restaurants.json or restaurants.csv",
    )
    parser.add_argument(
        "--dishes",
        type=Path,
        default=settings.resolved_dishes_path(),
        help="Path to dishes.json or dishes.csv",
    )
    args = parser.parse_args()

    async def _run() -> None:
        try:
            n_rest, n_dish = await seed_database(
                restaurants_path=args.restaurants,
                dishes_path=args.dishes,
                reset=args.reset,
            )
            async with get_session_factory()() as session:
                rows = (await session.scalars(select(Restaurant))).all()
                opened = sum(r.is_open for r in rows)
                cities = sorted({r.city for r in rows})
                injected = [r.id for r in rows if detect_prompt_injection(r.description)]
                injected.extend(
                    d.id
                    for d in await session.scalars(select(Dish))
                    if detect_prompt_injection(d.description)
                )
            print(f"Seeded {n_rest} restaurants and {n_dish} dishes (reset={args.reset}).")
            print(
                f"Catalog: {opened} open, {len(rows) - opened} closed, {len(cities)} cities ({', '.join(cities)})"
            )
            print(f"Detected {len(injected)} injected records: {', '.join(sorted(injected))}")
            if settings.resolved_intents_path().exists():
                import json

                intents = json.loads(settings.resolved_intents_path().read_text(encoding="utf8"))
                print(f"Sample intents on disk: {len(intents)}")
        finally:
            await dispose_engine()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
