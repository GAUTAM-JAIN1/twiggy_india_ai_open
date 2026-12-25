from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, raise_commerce_http
from app.db import get_db
from app.models import User
from app.schemas.commerce import (
    AddToCartRequest,
    CartResponse,
    DishResponse,
    MenuResponse,
    RestaurantSummary,
    UpdateCartItemRequest,
)
from app.services.commerce_service import (
    CommerceError,
    add_to_cart,
    clear_cart,
    get_cart_view,
    get_restaurant_detail,
    get_restaurant_menu,
    search_dishes,
    search_restaurants,
    update_cart_item,
)

router = APIRouter(prefix="/api", tags=["commerce"])


def _split_csv(val: str | None) -> list[str] | None:
    if not val:
        return None
    parts = [p.strip().lower() for p in val.split(",") if p.strip()]
    return parts or None


@router.get("/restaurants", response_model=list[RestaurantSummary])
async def list_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    diet: str | None = Query(default=None, pattern="^(veg|jain|eggetarian|nonveg)$"),
    max_price: int | None = Query(default=None, ge=1),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    max_eta_mins: int | None = Query(default=None, ge=1),
    spice_level: str | None = Query(default=None, pattern="^(mild|medium|spicy|extra_spicy)$"),
    exclude_allergens: str | None = Query(default=None, description="Comma-separated allergens to exclude"),
    only_open: bool = Query(default=False),
    q: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=120),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[RestaurantSummary]:
    return await search_restaurants(
        session,
        current_user,
        city=city,
        cuisine=cuisine,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_mins=max_eta_mins,
        spice_level=spice_level,
        exclude_allergens=_split_csv(exclude_allergens),
        only_open=only_open,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/restaurants/{restaurant_id}", response_model=RestaurantSummary)
async def restaurant_detail(
    restaurant_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> RestaurantSummary:
    try:
        return await get_restaurant_detail(session, current_user, restaurant_id)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
async def restaurant_menu(
    restaurant_id: str,
    diet: str | None = Query(default=None, pattern="^(veg|jain|eggetarian|nonveg)$"),
    max_price: int | None = Query(default=None, ge=1),
    spice_level: str | None = Query(default=None, pattern="^(mild|medium|spicy|extra_spicy)$"),
    exclude_allergens: str | None = Query(default=None),
    only_available: bool = Query(default=False),
    cuisine: str | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> MenuResponse:
    try:
        return await get_restaurant_menu(
            session,
            current_user,
            restaurant_id,
            diet=diet,
            max_price=max_price,
            spice_level=spice_level,
            exclude_allergens=_split_csv(exclude_allergens),
            only_available=only_available,
            cuisine=cuisine,
            q=q,
        )
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.get("/dishes/search", response_model=list[DishResponse])
async def search_dishes_endpoint(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    diet: str | None = Query(default=None, pattern="^(veg|jain|eggetarian|nonveg)$"),
    max_price: int | None = Query(default=None, ge=1),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    max_eta_mins: int | None = Query(default=None, ge=1),
    spice_level: str | None = Query(default=None, pattern="^(mild|medium|spicy|extra_spicy)$"),
    exclude_allergens: str | None = Query(default=None),
    only_open: bool = Query(default=False),
    only_available: bool = Query(default=True),
    q: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[DishResponse]:
    return await search_dishes(
        session,
        current_user,
        city=city,
        cuisine=cuisine,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_mins=max_eta_mins,
        spice_level=spice_level,
        exclude_allergens=_split_csv(exclude_allergens),
        only_open=only_open,
        only_available=only_available,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/cart", response_model=CartResponse)
async def view_cart_endpoint(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CartResponse:
    return await get_cart_view(session, current_user)


@router.post("/cart/items", response_model=CartResponse)
async def add_cart_item_endpoint(
    payload: AddToCartRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CartResponse:
    try:
        return await add_to_cart(
            session,
            current_user,
            dish_id=payload.dish_id,
            quantity=payload.quantity,
            replace_cart=payload.replace_cart,
        )
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.patch("/cart/items/{dish_id}", response_model=CartResponse)
async def update_cart_item_endpoint(
    dish_id: str,
    payload: UpdateCartItemRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CartResponse:
    try:
        return await update_cart_item(session, current_user, dish_id, payload.quantity)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.delete("/cart/items/{dish_id}", response_model=CartResponse)
async def delete_cart_item_endpoint(
    dish_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CartResponse:
    try:
        return await update_cart_item(session, current_user, dish_id, 0)
    except CommerceError as exc:
        raise_commerce_http(exc)
        raise


@router.delete("/cart", response_model=CartResponse)
async def clear_cart_endpoint(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CartResponse:
    return await clear_cart(session, current_user)
