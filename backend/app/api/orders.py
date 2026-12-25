from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, raise_commerce_http
from app.db import get_db, get_session_factory
from app.models import OrderEvent, User
from app.models._types import ensure_utc
from app.schemas.orders import (
    CancelOrderRequest,
    OrderPreviewResponse,
    OrderResponse,
    PlaceOrderRequest,
)
from app.services.commerce_service import (
    CommerceError,
    cancel_order,
    get_order,
    list_orders,
    place_order,
    preview_order,
)
from app.services.order_simulator import TERMINAL_STATUSES, event_broker

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewResponse)
async def preview_order_endpoint(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> OrderPreviewResponse:
    try:
        return await preview_order(session, current_user)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def place_order_endpoint(
    payload: PlaceOrderRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> OrderResponse:
    try:
        return await place_order(
            session,
            current_user,
            confirmation_id=payload.confirmation_id,
            delivery_address=payload.delivery_address,
            high_value_confirmed=payload.high_value_confirmed,
        )
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.get("", response_model=list[OrderResponse])
async def list_orders_endpoint(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[OrderResponse]:
    return await list_orders(session, current_user)


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order_endpoint(
    order_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> OrderResponse:
    try:
        return await get_order(session, current_user, order_id)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.post("/{order_id}/cancel", response_model=OrderResponse)
async def cancel_order_endpoint(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> OrderResponse:
    try:
        reason = payload.reason if payload else "Cancelled by user"
        return await cancel_order(session, current_user, order_id, reason=reason)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


def _format_sse(event_name: str, data: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"


@router.get("/{order_id}/stream")
async def stream_order_events(
    order_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Server-Sent Events (SSE) endpoint for real-time persisted order tracking."""
    try:
        initial_order = await get_order(session, current_user, order_id)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise

    async def event_generator() -> AsyncIterator[str]:
        queue = event_broker.subscribe(order_id)
        seen_ids: set[int] = set()
        session_factory = get_session_factory()
        try:
            # 1. Replay all existing persisted events in chronological order
            for ev in initial_order.events:
                seen_ids.add(ev.id)
                yield _format_sse(
                    "order_event",
                    {
                        "id": ev.id,
                        "order_id": ev.order_id,
                        "status": ev.status,
                        "message": ev.message,
                        "created_at": ev.created_at.isoformat(),
                    },
                )
            if initial_order.status in TERMINAL_STATUSES:
                yield _format_sse("stream_end", {"order_id": order_id, "status": initial_order.status})
                return

            # 2. Stream live events via broker + DB safety poll (works across multi-worker deploys)
            while True:
                if await request.is_disconnected():
                    break
                try:
                    live_ev = await asyncio.wait_for(queue.get(), timeout=2.0)
                    ev_id = int(live_ev["id"])
                    if ev_id not in seen_ids:
                        seen_ids.add(ev_id)
                        yield _format_sse("order_event", live_ev)
                    if live_ev.get("status") in TERMINAL_STATUSES:
                        yield _format_sse(
                            "stream_end",
                            {"order_id": order_id, "status": live_ev["status"]},
                        )
                        break
                except asyncio.TimeoutError:
                    # DB fallback check + SSE keepalive comment
                    async with session_factory() as poll_session:
                        rows = (
                            await poll_session.execute(
                                select(OrderEvent)
                                .where(OrderEvent.order_id == order_id)
                                .order_by(OrderEvent.created_at, OrderEvent.id)
                            )
                        ).scalars().all()
                    terminal_status: str | None = None
                    for ev in rows:
                        if ev.id not in seen_ids:
                            seen_ids.add(ev.id)
                            payload = {
                                "id": ev.id,
                                "order_id": ev.order_id,
                                "status": ev.status,
                                "message": ev.message,
                                "created_at": ensure_utc(ev.created_at).isoformat(),
                            }
                            yield _format_sse("order_event", payload)
                            if ev.status in TERMINAL_STATUSES:
                                terminal_status = ev.status
                    if terminal_status:
                        yield _format_sse(
                            "stream_end",
                            {"order_id": order_id, "status": terminal_status},
                        )
                        break
                    yield ": keepalive\n\n"
        finally:
            event_broker.unsubscribe(order_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
