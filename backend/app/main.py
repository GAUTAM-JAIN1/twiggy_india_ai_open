from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.groups import router as groups_router
from app.api.picks import router as picks_router
from app.api.voice import router as voice_router
from app.api.commerce import router as commerce_router
from app.api.eval import router as eval_router
from app.api.orders import router as orders_router
from app.config import BASE_DIR, get_settings
from app.db import dispose_engine, get_session_factory, init_db
from app.mcp_server import build_mcp_asgi_app, mcp
from app.models import Dish, Restaurant
from app.services.order_simulator import run_order_simulator_loop
from ml import injection_model, nlu_model

ML_METRICS_PATH = Path(__file__).resolve().parents[1] / "ml" / "metrics.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

# Build MCP Streamable HTTP sub-app before lifespan starts so mcp.session_manager is initialized
mcp_asgi_app, _mcp_inner_app = build_mcp_asgi_app()


class DirectMCPDispatchMiddleware:
    """Dispatch exact `/mcp` and `/mcp/` requests directly to the MCP ASGI app.

    Avoids Starlette Mount's 307 redirect on POST `/mcp` -> `/mcp/` so remote MCP
    clients that do not follow POST redirects work identically on both paths.
    """

    def __init__(self, app: ASGIApp, mcp_app: ASGIApp) -> None:
        self.app = app
        self.mcp_app = mcp_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in {"/mcp", "/mcp/"}:
            mcp_scope = dict(scope)
            mcp_scope["path"] = "/"
            mcp_scope["raw_path"] = b"/"
            mcp_scope["root_path"] = scope.get("root_path", "") + "/mcp"
            await self.mcp_app(mcp_scope, receive, send)
            return
        await self.app(scope, receive, send)


def _ml_status_payload() -> dict:
    inj_path = injection_model.get_artifact_path()
    nlu_path = nlu_model.get_nlu_artifact_path()
    inj_exists = inj_path.is_file()
    nlu_exists = nlu_path.is_file()

    # Check live load state (attempt lazy load if artifact exists).
    inj_loaded = injection_model._load_model() is not None if inj_exists else False
    nlu_loaded = nlu_model._load_bundle() is not None if nlu_exists else False

    metrics: dict = {}
    if ML_METRICS_PATH.is_file():
        try:
            metrics = json.loads(ML_METRICS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metrics = {}

    return {
        "models_loaded": {
            "injection_classifier": inj_loaded,
            "nlu_bundle": nlu_loaded,
            "city_recommender": True,
        },
        "artifact_sizes_kb": {
            "injection_clf": round(inj_path.stat().st_size / 1024, 1) if inj_exists else 0.0,
            "nlu_bundle": round(nlu_path.stat().st_size / 1024, 1) if nlu_exists else 0.0,
        },
        "metrics": metrics,
        "architecture": (
            "Neuro-Symbolic Hybrid (Custom ML NLU + City Recommender + "
            "Injection Guard + Waiter FSM + Groq Fallback)"
        ),
    }


async def ensure_seeded_if_empty() -> None:
    """Idempotently seed official catalog on fresh databases when AUTO_SEED_IF_EMPTY is enabled."""
    settings = get_settings()
    if not settings.auto_seed_if_empty:
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        rest_count = (await session.execute(select(func.count(Restaurant.id)))).scalar_one()
    if rest_count > 0:
        return
    rest_path = Path(settings.restaurants_data_path)
    dish_path = Path(settings.dishes_data_path)
    if not rest_path.is_absolute():
        rest_path = BASE_DIR / rest_path
    if not dish_path.is_absolute():
        dish_path = BASE_DIR / dish_path
    if not (rest_path.is_file() and dish_path.is_file()):
        logger.warning("AUTO_SEED_IF_EMPTY skipped: data files not found (%s, %s)", rest_path, dish_path)
        return
    from scripts.seed import seed_database

    n_rest, n_dish = await seed_database(rest_path, dish_path, reset=False)
    logger.info("Auto-seeded empty database: %s restaurants, %s dishes", n_rest, n_dish)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    if settings.auto_init_db:
        await init_db()
    if settings.auto_seed_if_empty:
        await ensure_seeded_if_empty()

    stop_event = asyncio.Event()
    sim_task: asyncio.Task | None = None
    if settings.simulator_enabled:
        sim_task = asyncio.create_task(
            run_order_simulator_loop(get_session_factory(), stop_event)
        )

    async with mcp.session_manager.run():
        logger.info("%s ready (MCP Streamable HTTP at /mcp)", settings.app_name)
        try:
            yield
        finally:
            stop_event.set()
            if sim_task is not None:
                try:
                    await asyncio.wait_for(sim_task, timeout=5.0)
                except asyncio.TimeoutError:
                    sim_task.cancel()
            await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description=(
            "Production backend for Twiggy Genie — Indian food-delivery Commerce REST API "
            "and Remote Streamable HTTP MCP Server (/mcp)."
        ),
        lifespan=lifespan,
    )

    origins = settings.cors_origin_list()
    app.add_middleware(DirectMCPDispatchMiddleware, mcp_app=mcp_asgi_app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router)
    app.include_router(groups_router)
    app.include_router(picks_router)
    app.include_router(chat_router)
    app.include_router(voice_router)
    app.include_router(eval_router)
    app.include_router(commerce_router)
    app.include_router(orders_router)

    @app.get("/health", tags=["meta"])
    async def health() -> dict:
        session_factory = get_session_factory()
        async with session_factory() as session:
            rest_count = (await session.execute(select(func.count(Restaurant.id)))).scalar_one()
            dish_count = (await session.execute(select(func.count(Dish.id)))).scalar_one()
        ml_ready = (
            injection_model.get_artifact_path().is_file()
            and nlu_model.get_nlu_artifact_path().is_file()
        )
        return {
            "status": "ok",
            "service": settings.app_name,
            "restaurants": rest_count,
            "dishes": dish_count,
            "mcp_endpoint": "/mcp",
            "ml_ready": ml_ready,
        }

    @app.get("/api/ml/status", tags=["meta"])
    async def ml_status() -> dict:
        return _ml_status_payload()

    return app


app = create_app()
