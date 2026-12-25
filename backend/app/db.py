from __future__ import annotations

import ssl
from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def normalize_async_database_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Normalize Postgres URLs (including Neon/Supabase) for SQLAlchemy + asyncpg.

    - Converts postgres:// and postgresql:// to postgresql+asyncpg://
    - Translates sslmode=* to asyncpg's connect_args['ssl']
    - Removes unsupported libpq query params like channel_binding
    """
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    connect_args: dict[str, Any] = {}
    if url.startswith("postgresql+asyncpg://"):
        parts = urlsplit(url)
        query_items = parse_qsl(parts.query, keep_blank_values=True)
        filtered: list[tuple[str, str]] = []
        for k, v in query_items:
            kl = k.lower()
            if kl == "sslmode":
                vl = v.lower()
                if vl in {"require", "prefer", "allow"}:
                    connect_args["ssl"] = "require"
                elif vl in {"verify-ca", "verify-full"}:
                    connect_args["ssl"] = ssl.create_default_context()
                elif vl == "disable":
                    connect_args["ssl"] = False
            elif kl == "channel_binding":
                # Not supported as a kwarg by asyncpg
                continue
            else:
                filtered.append((k, v))
        url = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment)
        )
    return url, connect_args


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_current_url: str | None = None


def build_engine(database_url: str | None = None) -> AsyncEngine:
    settings = get_settings()
    raw = database_url or settings.database_url
    normalized, connect_args = normalize_async_database_url(raw)

    kwargs: dict[str, Any] = {
        "echo": settings.debug,
        "connect_args": connect_args,
    }
    if normalized.startswith("sqlite"):
        kwargs["poolclass"] = NullPool
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 300
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20

    return create_async_engine(normalized, **kwargs)


def get_engine() -> AsyncEngine:
    global _engine, _session_factory, _current_url
    settings = get_settings()
    if _engine is None or _current_url != settings.database_url:
        _engine = build_engine(settings.database_url)
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        _current_url = settings.database_url
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def configure_database(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Rebind the global async engine/sessionmaker (used by tests or CLI scripts)."""
    global _engine, _session_factory, _current_url
    _engine = build_engine(database_url)
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    _current_url = database_url
    return _engine, _session_factory


async def dispose_engine() -> None:
    global _engine, _session_factory, _current_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _current_url = None


async def init_db() -> None:
    # Ensure all models are imported before creating metadata
    import app.models  # noqa: F401

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session
