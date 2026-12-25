"""Background order lifecycle simulator with persisted OrderEvents and SSE pub/sub."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.models import Order, OrderEvent
from app.models._types import ensure_utc, utc_now

logger = logging.getLogger(__name__)

ORDER_LIFECYCLE: list[str] = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]

NEXT_STAGE: dict[str, tuple[str, str]] = {
    "PLACED": ("ACCEPTED", "Restaurant has accepted your order and assigned a chef."),
    "ACCEPTED": ("PREPARING", "Your dishes are being freshly prepared in the kitchen."),
    "PREPARING": ("OUT_FOR_DELIVERY", "Delivery partner picked up your order and is on the way."),
    "OUT_FOR_DELIVERY": ("DELIVERED", "Order delivered. Enjoy your meal!"),
}

TERMINAL_STATUSES = {"DELIVERED", "CANCELLED"}


class OrderEventBroker:
    """In-process pub/sub broker for low-latency SSE notifications."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    def subscribe(self, order_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[order_id].add(queue)
        return queue

    def unsubscribe(self, order_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(order_id)
        if subs:
            subs.discard(queue)
            if not subs:
                self._subscribers.pop(order_id, None)

    def publish(self, order_id: str, event_payload: dict[str, Any]) -> None:
        for queue in list(self._subscribers.get(order_id, ())):
            queue.put_nowait(event_payload)


event_broker = OrderEventBroker()


async def advance_order_once(session: AsyncSession, order_id: str) -> OrderEvent | None:
    """Force-advance a single active order by one stage (used by tests/admin helpers)."""
    order = (await session.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if order is None or order.status not in NEXT_STAGE:
        return None
    next_status, message = NEXT_STAGE[order.status]
    now = utc_now()
    order.status = next_status
    order.last_status_at = now
    order.updated_at = now
    ev = OrderEvent(order_id=order.id, status=next_status, message=message, created_at=now)
    session.add(ev)
    await session.commit()
    await session.refresh(ev)

    event_broker.publish(
        order.id,
        {
            "id": ev.id,
            "order_id": ev.order_id,
            "status": ev.status,
            "message": ev.message,
            "created_at": ensure_utc(ev.created_at).isoformat(),
        },
    )
    return ev


async def advance_due_orders(
    session_factory: async_sessionmaker[AsyncSession],
    stage_interval_seconds: float,
) -> int:
    """Advance all orders whose elapsed time in current stage exceeds stage_interval_seconds."""
    now = utc_now()
    cutoff = now - timedelta(seconds=stage_interval_seconds)
    published: list[tuple[str, dict[str, Any]]] = []

    async with session_factory() as session:
        stmt = (
            select(Order)
            .where(Order.status.in_(list(NEXT_STAGE.keys())))
            .where(Order.last_status_at <= cutoff)
        )
        if session.bind and session.bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)

        due_orders = (await session.execute(stmt)).scalars().all()
        if not due_orders:
            return 0

        events_created: list[tuple[Order, OrderEvent]] = []
        for order in due_orders:
            next_info = NEXT_STAGE.get(order.status)
            if next_info is None:
                continue
            next_status, message = next_info
            order.status = next_status
            order.last_status_at = now
            order.updated_at = now
            ev = OrderEvent(
                order_id=order.id,
                status=next_status,
                message=message,
                created_at=now,
            )
            session.add(ev)
            events_created.append((order, ev))

        await session.commit()
        for order, ev in events_created:
            await session.refresh(ev)
            published.append(
                (
                    order.id,
                    {
                        "id": ev.id,
                        "order_id": ev.order_id,
                        "status": ev.status,
                        "message": ev.message,
                        "created_at": ensure_utc(ev.created_at).isoformat(),
                    },
                )
            )

    for order_id, payload in published:
        event_broker.publish(order_id, payload)
    return len(published)


async def run_order_simulator_loop(
    session_factory: async_sessionmaker[AsyncSession],
    stop_event: asyncio.Event,
) -> None:
    settings = get_settings()
    poll_interval = max(0.2, settings.simulator_poll_interval_seconds)
    stage_interval = max(0.5, settings.simulator_stage_interval_seconds)
    logger.info(
        "Order lifecycle simulator started (poll=%.1fs, stage_interval=%.1fs)",
        poll_interval,
        stage_interval,
    )
    while not stop_event.is_set():
        try:
            count = await advance_due_orders(session_factory, stage_interval)
            if count:
                logger.info("Order simulator advanced %d order(s)", count)
        except Exception:
            logger.exception("Error while advancing orders in background simulator")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
        except asyncio.TimeoutError:
            continue
    logger.info("Order lifecycle simulator stopped")
