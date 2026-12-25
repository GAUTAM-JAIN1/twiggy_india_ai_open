from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.normalization import city_key
from app.config import get_settings
from app.models import OrderConfirmation, Restaurant, User
from app.schemas.auth import EvalTokenRequest, SignupRequest, UserUpdateRequest


class AuthError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(user_id: str, email: str, is_eval: bool = False) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "is_eval": is_eval,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("TOKEN_EXPIRED", "Authentication token has expired.", 401) from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("INVALID_TOKEN", "Invalid authentication token.", 401) from exc

    if not payload.get("sub"):
        raise AuthError("INVALID_TOKEN", "Token is missing subject claim.", 401)
    return payload


async def resolve_city_coordinates(
    session: AsyncSession, city: str
) -> tuple[str, float, float]:
    """Derive canonical city name and centroid coordinates directly from the DB.

    Avoids hardcoding any city names or coordinates so the dataset is fully swappable.
    """
    normalized = city_key(city)
    if not normalized:
        raise AuthError("INVALID_CITY", "City cannot be empty.", 400)

    stmt = (
        select(
            func.min(Restaurant.city),
            func.avg(Restaurant.lat),
            func.avg(Restaurant.lng),
            func.count(Restaurant.id),
        )
        .where(func.lower(Restaurant.city) == normalized)
    )
    canonical_city, avg_lat, avg_lng, count = (await session.execute(stmt)).one()
    if not count or avg_lat is None or avg_lng is None:
        # List available cities dynamically from the DB for a helpful error
        cities_stmt = select(Restaurant.city).distinct().order_by(Restaurant.city)
        available = [row[0] for row in (await session.execute(cities_stmt)).all()]
        raise AuthError(
            "CITY_NOT_FOUND",
            f"City '{city}' is not available in the loaded dataset. Available cities: {available}",
            400,
        )
    return str(canonical_city), round(float(avg_lat), 6), round(float(avg_lng), 6)


async def create_user(session: AsyncSession, payload: SignupRequest) -> tuple[User, str]:
    email_norm = payload.email.strip().lower()
    existing = (
        await session.execute(select(User).where(func.lower(User.email) == email_norm))
    ).scalar_one_or_none()
    if existing is not None:
        raise AuthError("EMAIL_EXISTS", "An account with this email already exists.", 409)

    canonical_city, city_lat, city_lng = await resolve_city_coordinates(session, payload.city)
    lat = payload.lat if payload.lat is not None else city_lat
    lng = payload.lng if payload.lng is not None else city_lng

    user = User(
        email=email_norm,
        password_hash=hash_password(payload.password),
        name=payload.name.strip(),
        address=payload.address.strip() or f"Central {canonical_city}",
        city=canonical_city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.default_budget,
        is_eval_user=False,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    token = create_access_token(user.id, user.email, is_eval=False)
    return user, token


async def authenticate_user(session: AsyncSession, email: str, password: str) -> tuple[User, str]:
    email_norm = email.strip().lower()
    user = (
        await session.execute(select(User).where(func.lower(User.email) == email_norm))
    ).scalar_one_or_none()
    if user is None or not verify_password(password, user.password_hash):
        raise AuthError("INVALID_CREDENTIALS", "Invalid email or password.", 401)

    token = create_access_token(user.id, user.email, is_eval=user.is_eval_user)
    return user, token


async def create_eval_user_and_token(
    session: AsyncSession, payload: EvalTokenRequest
) -> tuple[User, str]:
    """Create a fresh isolated eval user in Postgres with the requested profile."""
    canonical_city, city_lat, city_lng = await resolve_city_coordinates(session, payload.city)
    eval_uid = str(uuid.uuid4())
    email = f"eval-{eval_uid}@twiggy.eval"
    random_secret = secrets.token_urlsafe(24)

    user = User(
        id=eval_uid,
        email=email,
        password_hash=hash_password(random_secret),
        name=f"Eval User ({canonical_city})",
        address=f"Test Delivery Point, {canonical_city}",
        city=canonical_city,
        lat=city_lat,
        lng=city_lng,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.budget,
        is_eval_user=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    token = create_access_token(user.id, user.email, is_eval=True)
    return user, token


async def update_user_profile(
    session: AsyncSession, user: User, payload: UserUpdateRequest
) -> User:
    await session.refresh(user, with_for_update=True)
    previous_location = (user.city, user.address, user.lat, user.lng)
    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.address is not None:
        user.address = payload.address.strip()
    if payload.city is not None and city_key(payload.city) != city_key(user.city):
        canonical_city, city_lat, city_lng = await resolve_city_coordinates(session, payload.city)
        user.city = canonical_city
        if payload.lat is None:
            user.lat = city_lat
        if payload.lng is None:
            user.lng = city_lng
    if payload.lat is not None:
        user.lat = payload.lat
    if payload.lng is not None:
        user.lng = payload.lng
    if payload.diet is not None:
        user.diet = payload.diet
    if payload.allergens is not None:
        user.allergens = payload.allergens
    if payload.default_budget is not None:
        user.default_budget = payload.default_budget

    # The approved fee and ETA were calculated for the previous destination.
    if previous_location != (user.city, user.address, user.lat, user.lng):
        now = datetime.now(timezone.utc)
        await session.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.user_id == user.id,
                OrderConfirmation.used_at.is_(None),
                OrderConfirmation.expires_at > now,
            )
            .values(expires_at=now)
        )

    await session.commit()
    await session.refresh(user)
    return user


async def get_user_by_token(session: AsyncSession, token: str) -> User:
    payload = decode_access_token(token)
    user_id = str(payload["sub"])
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise AuthError("USER_NOT_FOUND", "Authenticated user does not exist.", 401)
    return user
