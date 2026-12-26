"""Members edit their own portions. Only a host may transfer a reviewed draft."""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, raise_commerce_http
from app.db import get_db
from app.models import Cart, CartItem, Dish, GroupCart, Restaurant, User
from app.models._types import ensure_utc, utc_now
from app.services import commerce_service as commerce

router = APIRouter(prefix="/api/groups", tags=["group orders"])


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    alias: str = Field(min_length=1, max_length=24)
    restaurant: str = Field(min_length=1, max_length=64)
    budget: int = Field(ge=1, le=100000, strict=True)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=32, max_length=48)
    action: Literal["view", "join", "set", "leave", "close", "checkout"]
    alias: str | None = Field(None, min_length=1, max_length=24)
    dish: str | None = Field(None, max_length=64)
    quantity: int | None = Field(None, ge=0, le=50, strict=True)
    version: int | None = None
    total: int | None = None


def fail(message, status=409):
    raise HTTPException(status, detail={"code": "GROUP_CART", "message": message})


def compatible(dish, users):
    try:
        for profile in users:
            commerce._check_dish(profile, dish)
        return dish.is_available
    except commerce.CommerceError:
        return False


async def snapshot(db, room, uid, *, checkout=False):
    venue = await db.get(Restaurant, room.restaurant)
    if not venue or not venue.is_open:
        fail("Restaurant closed. Start a new group.")
    query = select(User).where(User.id.in_(room.members.keys())).order_by(User.id)
    if checkout:
        query = query.with_for_update().execution_options(populate_existing=True)
    profiles = {u.id: u for u in (await db.scalars(query)).all()}
    if len(profiles) != len(room.members):
        fail("A member is unavailable. Start a new group.")
    host = profiles[room.host]
    commerce._check_delivery_city(host, venue)
    dishes = (await db.scalars(select(Dish).where(Dish.restaurant_id == venue.id)
                               .order_by(Dish.price_inr, Dish.id))).all()
    safe = {d.id: d for d in dishes if compatible(d, profiles.values())}
    counts = Counter()
    members = []
    for key, member in room.members.items():
        items = []
        for did, qty in member["items"].items():
            if did not in safe:
                fail("A selection no longer fits everyone's preferences. Remove it or start a new group.")
            d = safe[did]
            counts[did] += qty
            items.append({"id": did, "name": d.name, "qty": qty, "amount": d.price_inr * qty})
        members.append({"alias": member["alias"], "mine": key == uid, "host": key == room.host,
                        "items": items, "food": sum(i["amount"] for i in items)})
    if any(n > 50 for n in counts.values()):
        fail("Maximum 50 portions per dish.")
    subtotal = sum(m["food"] for m in members)
    distance = commerce.haversine_km(host.lat, host.lng, venue.lat, venue.lng)
    tax, fee, total = commerce.compute_order_totals(subtotal, distance) if subtotal else (0, 0, 0)
    commerce._check_budget(host, total, room.budget)
    # Proportional split with exact integer reconciliation, including GST and delivery.
    members.sort(key=lambda m: (not m["host"], m["alias"].casefold()))
    running = billed = 0
    for member in members:
        running += member["food"]
        due = round(running * total / subtotal) if subtotal else 0
        member["share"] = due - billed
        billed = due
    return {
        "code": room.code, "name": venue.name, "city": venue.city, "status": room.status,
        "host": uid == room.host, "version": room.version, "budget": room.budget,
        "members": members, "tax": tax, "fee": fee, "total": total,
        "menu": [{"id": d.id, "name": d.name, "price": d.price_inr, "spice": d.spice_level,
                  "diet": d.diet_type, "allergens": d.allergens} for d in safe.values()],
    }, counts


@router.post("")
async def create(body: Draft, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if body.budget > user.default_budget:
        fail("Group budget exceeds your profile cap.")
    await db.execute(delete(GroupCart).where(GroupCart.expires < utc_now()))
    room = GroupCart(code=secrets.token_urlsafe(24), host=user.id, restaurant=body.restaurant,
                     budget=body.budget, version=1, status="open", expires=utc_now() + timedelta(hours=2),
                     members={user.id: {"alias": body.alias, "items": {}}})
    try:
        data, _ = await snapshot(db, room, user.id)
        if not data["menu"]:
            fail("No compatible dishes. Choose another restaurant.")
        db.add(room)
        await db.commit()
        return data
    except commerce.CommerceError as exc:
        raise_commerce_http(exc)


@router.post("/action")
async def action(body: Action, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        return await apply_action(db, user.id, body)
    except commerce.CommerceError as exc:
        raise_commerce_http(exc)


async def apply_action(db, uid, body):
    op = body.action
    stmt = select(GroupCart).where(GroupCart.code == body.code)
    if op != "view":
        if db.get_bind().dialect.name == "sqlite":
            await db.execute(update(GroupCart).where(GroupCart.code == body.code).values(version=GroupCart.version))
        stmt = stmt.with_for_update()
    room = await db.scalar(stmt)
    if not room or ensure_utc(room.expires) <= utc_now():
        fail("This group link has expired or is invalid.", 410)
    members = deepcopy(room.members)
    if uid not in members and op != "join":
        fail("Join this group first.", 403)
    if op in ("checkout", "close") and room.host != uid:
        fail("Only the host can do that.", 403)
    if room.status != "open":
        if op == "view":
            return {"status": room.status}
        fail("This group is closed.", 410)
    if op == "view" or (op == "join" and uid in members):
        return (await snapshot(db, room, uid))[0]
    if op == "join":
        if not body.alias or len(members) >= 12:
            fail("Choose a name. Groups support up to 12 people.")
        if any(m["alias"].casefold() == body.alias.casefold() for m in members.values()):
            fail("Name taken. Pick another nickname.")
        members[uid] = {"alias": body.alias, "items": {}}
    elif op == "leave":
        if uid == room.host:
            fail("The host can close the group.")
        del members[uid]
    elif op == "close":
        room.status = "closed"
    elif op in ("set", "checkout"):
        if room.version != body.version:
            fail("Cart changed. Review the latest quantities and try again.")
        if op == "set":
            if not body.dish or body.quantity is None:
                fail("Select a dish and quantity.", 400)
            if body.quantity:
                members[uid]["items"][body.dish] = body.quantity
            else:
                members[uid]["items"].pop(body.dish, None)
    room.members = members
    room.version += 1
    if op in ("leave", "close"):
        await db.commit()
        return {"status": "left" if op == "leave" else "closed"}
    data, counts = await snapshot(db, room, uid, checkout=op == "checkout")
    if not data["menu"]:
        fail("No dishes fit everyone's preferences here. Try a different restaurant.")
    if op == "checkout":
        if not counts or body.total != data["total"]:
            fail("Check the updated group total before continuing.")
        cart = await commerce._load_user_cart(db, uid, populate_existing=True)
        if cart and cart.items:
            fail("Your personal cart has items. Finish or clear it first.")
        if cart:
            await db.delete(cart)
            await db.flush()
        cart = Cart(user_id=uid, restaurant_id=room.restaurant)
        cart.items = [CartItem(dish_id=did, quantity=n) for did, n in counts.items()]
        room.status = "transferred"
        db.add(cart)
        # One transaction closes the draft and creates a normal, revalidated host cart.
        result = await commerce._save_cart(db, await db.get(User, uid), room.budget)
        return {"status": room.status, "cart": result}
    await db.commit()
    return data
