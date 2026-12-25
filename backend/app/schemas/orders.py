from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.commerce import GuardrailWarning
from app.schemas.common import OrderStatus


class OrderPreviewResponse(BaseModel):
    confirmation_id: str
    cart_hash: str
    restaurant_id: str
    restaurant_name: str
    items: list[dict[str, Any]]
    subtotal_inr: int
    tax_inr: int
    delivery_fee_inr: int
    total_inr: int
    high_value_order: bool
    high_value_threshold_inr: int
    requires_explicit_confirmation: bool
    requires_high_value_confirm: bool
    eta_mins: int
    distance_km: float
    expires_at: datetime
    warnings: list[GuardrailWarning] = Field(default_factory=list)


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=1, max_length=64)
    high_value_confirmed: bool = Field(default=False, strict=True)
    delivery_address: str | None = Field(default=None, max_length=500)


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default="Cancelled by user", max_length=500)


class OrderEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: str
    status: OrderStatus
    message: str
    created_at: datetime


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    restaurant_id: str
    restaurant_name: str | None = None
    confirmation_id: str
    status: OrderStatus
    subtotal_inr: int
    tax_inr: int
    delivery_fee_inr: int
    total_inr: int
    high_value_order: bool
    eta_mins: int
    delivery_address: str
    items_snapshot: list[dict[str, Any]]
    cancellation_reason: str | None = None
    can_cancel: bool = False
    last_status_at: datetime
    created_at: datetime
    updated_at: datetime
    events: list[OrderEventResponse] = Field(default_factory=list)
