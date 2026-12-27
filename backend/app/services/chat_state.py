"""Short SQL transactions around each turn. Never hold a lock while streaming."""

import asyncio
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from app.db import get_session_factory
from app.models import ChatSession, Order, OrderConfirmation, Restaurant
from app.models._types import ensure_utc, utc_now


async def begin_turn(user_id: str, session_id: str) -> ChatSession | None:
    turn_id = str(uuid4())
    async with get_session_factory()() as db:
        key = (user_id, session_id)
        row = await db.get(ChatSession, key)
        if row is None:
            row = ChatSession(user_id=user_id, session_id=session_id, turn_id=turn_id)
            db.add(row)
            try:
                await db.commit()
            except IntegrityError:  # simultaneous first turn
                return None
        else:
            claim = None
            for attempt in range(4):
                claim = await db.execute(
                    update(ChatSession)
                    .where(
                        ChatSession.user_id == user_id,
                        ChatSession.session_id == session_id,
                        or_(
                            ChatSession.turn_id.is_(None),
                            ChatSession.updated_at < utc_now() - timedelta(minutes=3),
                        ),
                    )
                    .values(turn_id=turn_id)
                    .execution_options(synchronize_session=False)
                )
                if claim.rowcount:
                    break
                if attempt < 3:
                    await db.commit()
                    await asyncio.sleep(0.15)
            if not claim or not claim.rowcount:
                return None
            await db.refresh(row)
            # A pending approval is consumed by this turn even if it fails or disconnects.
            pending = row.pending
            preserved_ctx: dict = {}
            if pending:
                for key in ("budget_inr", "extra_allergens"):
                    if key in pending:
                        preserved_ctx[key] = pending[key]
                if pending.get("consultation"):
                    preserved_ctx["consultation"] = pending["consultation"]
                if pending.get("last_restaurant"):
                    preserved_ctx["last_restaurant"] = pending["last_restaurant"]
                if pending.get("hinglish"):
                    preserved_ctx["hinglish"] = pending.get("hinglish", False)
            preserved_consultation = preserved_ctx or None
            if pending and pending.get("confirmation_id"):
                quote = await db.get(OrderConfirmation, pending["confirmation_id"])
                if (
                    quote is None or quote.user_id != user_id or quote.used_at is not None
                    or ensure_utc(quote.expires_at) <= utc_now()
                ):
                    pending = preserved_consultation
            row.pending = preserved_consultation
            await db.commit()
            db.expunge(row)
            row.pending = pending
        return row


async def finish_turn(row: ChatSession, message: str, answer: str, pending: dict | None, restaurants=()):
    # Only IDs and names from successful tools can ground a later menu offer.
    history = row.history + [
        {"role": "user", "content": message},
        {"role": "assistant", "content": answer[:4000], "restaurants": list(restaurants)},
    ]
    async with get_session_factory()() as db:
        await db.execute(
            update(ChatSession)
            .where(
                ChatSession.user_id == row.user_id,
                ChatSession.session_id == row.session_id,
                ChatSession.turn_id == row.turn_id,
            )
            .values(history=history[-12:], pending=pending, turn_id=None)
        )
        await db.commit()


async def recent_orders(user_id: str) -> list[dict]:
    async with get_session_factory()() as db:
        rows = await db.execute(
            select(Order, Restaurant.name)
            .join(Restaurant)
            .where(Order.user_id == user_id, Order.status != "CANCELLED")
            .order_by(Order.created_at.desc())
            .limit(5)
        )
        return [
            {
                "order_id": order.id,
                "restaurant_id": order.restaurant_id,
                "restaurant": name,
                "status": order.status,
                "items": [
                    {k: item[k] for k in ("dish_id", "name", "quantity")}
                    for item in order.items_snapshot
                ],
            }
            for order, name in rows
        ]
