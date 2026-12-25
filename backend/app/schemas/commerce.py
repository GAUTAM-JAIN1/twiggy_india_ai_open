from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import DietType, SpiceLevel


class GuardrailWarning(BaseModel):
    code: str
    severity: str = "warning"
    message: str
    dish_id: str | None = None
    details: dict = Field(default_factory=dict)


class RestaurantSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    area: str
    lat: float
    lng: float
    price_band: int | None = None
    cuisines: list[str]
    rating: float
    is_open: bool
    open_hours: str
    description: str
    distance_km: float | None = None
    avg_prep_time_mins: int | None = None
    eta_mins: int | None = None
    untrusted_description_flag: bool = False


class DishResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    restaurant_name: str | None = None
    city: str | None = None
    restaurant_is_open: bool | None = None
    name: str
    description: str
    cuisine: str
    diet_type: DietType
    is_jain_friendly: bool
    spice_score: int | None = None
    spice_level: SpiceLevel
    allergens: list[str]
    price_inr: int
    prep_time_mins: int
    rating: float
    is_available: bool
    eta_mins: int | None = None
    distance_km: float | None = None
    diet_compatible: bool | None = None
    allergen_conflicts: list[str] = Field(default_factory=list)
    untrusted_description_flag: bool = False


class MenuResponse(BaseModel):
    restaurant: RestaurantSummary
    dishes: list[DishResponse]
    total_dishes: int


class AddToCartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=64)
    quantity: int = Field(default=1, ge=1, le=50)
    replace_cart: bool = False


class UpdateCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=0, le=50)


class CartItemView(BaseModel):
    dish_id: str
    name: str
    diet_type: DietType
    is_jain_friendly: bool
    spice_level: SpiceLevel
    allergens: list[str]
    unit_price_inr: int
    quantity: int
    line_total_inr: int
    prep_time_mins: int
    is_available: bool
    warnings: list[GuardrailWarning] = Field(default_factory=list)


class CartResponse(BaseModel):
    cart_id: str | None = None
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    restaurant_is_open: bool | None = None
    items: list[CartItemView] = Field(default_factory=list)
    item_count: int = 0
    subtotal_inr: int = 0
    tax_inr: int = 0
    delivery_fee_inr: int = 0
    total_inr: int = 0
    cart_hash: str | None = None
    eta_mins: int | None = None
    warnings: list[GuardrailWarning] = Field(default_factory=list)
