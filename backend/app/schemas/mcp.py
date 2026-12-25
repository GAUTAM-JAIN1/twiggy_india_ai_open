"""Wire schemas for the existing MCP success and error dictionaries."""

from typing import Any

from typing_extensions import NotRequired, TypedDict

from app.schemas.commerce import CartResponse, MenuResponse, RestaurantSummary
from app.schemas.common import DietType
from app.schemas.orders import OrderPreviewResponse, OrderResponse


class ToolError(TypedDict):
    code: str
    message: str
    details: dict[str, Any]


class ToolResult(TypedDict):
    ok: bool
    error: NotRequired[ToolError]


class SearchProfile(TypedDict):
    city: str
    diet: DietType
    allergens: list[str]
    default_budget: int


class SearchData(TypedDict):
    restaurants: list[RestaurantSummary]
    count: int
    user_profile: SearchProfile


class SearchResult(ToolResult):
    data: NotRequired[SearchData]


class MenuResult(ToolResult):
    data: NotRequired[MenuResponse]


class CartResult(ToolResult):
    data: NotRequired[CartResponse]


class PreviewResult(ToolResult):
    data: NotRequired[OrderPreviewResponse]


class OrderResult(ToolResult):
    data: NotRequired[OrderResponse]
