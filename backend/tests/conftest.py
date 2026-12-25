from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.db import configure_database, dispose_engine, init_db
from app.main import app, mcp
from scripts.seed import seed_database


@pytest.fixture(scope="session")
def official_dataset_dir() -> Path:
    return REPO_ROOT / "data" / "official"


@pytest_asyncio.fixture(scope="session")
async def test_db_ready(official_dataset_dir: Path, tmp_path_factory: pytest.TempPathFactory):
    test_db_url = os.environ.get("TEST_DATABASE_URL")
    if not test_db_url:
        db_file = tmp_path_factory.mktemp("twiggy_db") / "test.db"
        test_db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"

    os.environ["DATABASE_URL"] = test_db_url
    os.environ["SIMULATOR_ENABLED"] = "false"
    get_settings.cache_clear()
    configure_database(test_db_url)

    await init_db()
    await seed_database(
        restaurants_path=official_dataset_dir / "restaurants.json",
        dishes_path=official_dataset_dir / "dishes.json",
        reset=True,
    )
    yield test_db_url
    await dispose_engine()


@pytest_asyncio.fixture(scope="session")
async def client(test_db_ready: str):
    """Run MCP session_manager inside a single dedicated task so anyio cancel scopes
    enter and exit cleanly in the same task across pytest-asyncio fixture teardown.
    """
    import asyncio

    ready = asyncio.Event()
    shutdown = asyncio.Event()
    startup_error: list[BaseException] = []

    async def _run_mcp_lifespan() -> None:
        try:
            async with mcp.session_manager.run():
                ready.set()
                await shutdown.wait()
        except BaseException as exc:
            startup_error.append(exc)
            ready.set()

    task = asyncio.create_task(_run_mcp_lifespan())
    await ready.wait()
    if startup_error:
        raise startup_error[0]

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        shutdown.set()
        await task
