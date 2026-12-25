"""Run the real ASGI app against a fresh temporary SQLite database in a CLI process."""

import argparse
import asyncio
import logging
import math
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings
from app.data_loader import load_dishes, load_restaurants
from app.services import llm

from scripts.eval_case import Case, CheckFailed
from scripts.eval_checkpoint import checkpoint, fingerprint, restore
from scripts.eval_metrics import estimate_cost, markdown
from scripts.eval_official import load_intents, select_cases


async def evaluate(case):
    records = []
    handle = llm.usage_log.set(records)
    start = perf_counter()
    try:
        for action in (case.execute, case.verify_state):
            try:
                await action()
            except CheckFailed as exc:
                case.failures.append(str(exc))
            except httpx.HTTPStatusError as exc:
                case.failures.append(f"HTTP {exc.response.status_code} at {exc.request.url.path}")
            except (
                ValueError,
                KeyError,
                TypeError,
                IndexError,
                AttributeError,
                RuntimeError,
                httpx.RequestError,
            ) as exc:
                case.failures.append(f"{action.__name__} {type(exc).__name__}: {str(exc)[:250]}")
    finally:
        elapsed = (perf_counter() - start) * 1000
        llm.usage_log.reset(handle)
    cost = estimate_cost(records)
    reasons = case.failures + case.violations
    return {
        **case.intent,
        "category": getattr(case, "category", None),
        "outcome": getattr(case, "outcome", None),
        "task_success": not reasons,
        "constraint_violation": bool(case.violations),
        "tool_calls_count": case.calls,
        "latency_ms": elapsed,
        "estimated_cost_usd": cost,
        "cost_warning": "Usage or pricing unavailable" if cost is None else None,
        "model_usage": records,
        "failures": reasons,
        "violations": case.violations,
        "steps": case.steps,
    }


async def run(args, folder):
    # Never reset the developer's or judge's database, even in live mode.
    os.environ.update(
        DATABASE_URL=f"sqlite+aiosqlite:///{folder.as_posix()}/eval.db", SIMULATOR_ENABLED="false"
    )
    get_settings.cache_clear()
    settings = get_settings()
    from app.main import app

    from scripts.seed import seed_database

    logging.getLogger().setLevel(logging.WARNING)
    intents = load_intents(settings.resolved_intents_path())
    selected = select_cases(intents, None if args.all else args.limit)
    if not selected:
        raise SystemExit("No intents available")
    rp, dp = settings.resolved_restaurants_path(), settings.resolved_dishes_path()
    identity = {
        "mode": "Smoke (mock LLM)" if args.mock_llm else "Live LLM",
        "provider": None if args.mock_llm else settings.llm_provider,
        "model": None
        if args.mock_llm
        else settings.llm_model or llm.PROVIDERS[settings.llm_provider][1],
        "database": "temporary SQLite",
        "checkpoint": fingerprint(settings, selected),
    }
    saved = restore(args.output, identity, selected, resume=args.resume)
    if saved:
        print(f"Resuming {saved['completed']}/{len(selected)} completed intents.", file=sys.stderr)
        if saved["status"] == "complete":
            return saved
    if not args.mock_llm and not getattr(settings, settings.llm_provider + "_api_key"):
        raise SystemExit(
            f"Missing {settings.llm_provider.upper()}_API_KEY in .env. For offline smoke only, pass --mock-llm."
        )
    restaurants = {r.id: r for r in load_restaurants(rp)}
    dishes = {d.id: d for d in load_dishes(dp, list(restaurants.values()))}
    await seed_database(rp, dp)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client,
    ):

        async def evaluate_one(intent):
            return await evaluate(Case(client, intent, restaurants, dishes, args.mock_llm))

        return await run_selected(args, identity, selected, saved, evaluate_one)


async def run_selected(args, identity, selected, saved, evaluate_one):
    """Persist each final grade, including genuine failures, before starting another case."""
    rows = list(saved["results"]) if saved else []
    attempts = list(saved["interrupted_attempts"]) if saved else []
    report = checkpoint(args.output, identity, rows, attempts, args.delay)
    for index, intent in enumerate(selected[len(rows) :]):
        if index and args.delay:
            await asyncio.sleep(args.delay)
        row = await evaluate_one(intent)
        # A provider rejection leaves this intent unfinished. Never retry
        # away an actual safety breach or an independent grading failure.
        if (
            not args.mock_llm
            and not row["constraint_violation"]
            and row["failures"]
            and all("HTTP 429" in failure for failure in row["failures"])
        ):
            attempts.append(row)
            report = checkpoint(args.output, identity, rows, attempts, args.delay, paused=True)
            print(f"Paused on intent {intent['id']}: {row['failures'][0]}", file=sys.stderr)
            break
        rows.append(row)
        report = checkpoint(args.output, identity, rows, attempts, args.delay)
        print(
            f"{intent['id']} {'PASS' if row['task_success'] else 'FAIL'} "
            f"({len(rows)}/{len(selected)} saved)",
            file=sys.stderr,
            flush=True,
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--limit", type=int, default=25)
    group.add_argument("--all", action="store_true")
    parser.add_argument(
        "--mock-llm", action="store_true", help="Script only the planner. No API credits."
    )
    parser.add_argument("--delay", type=float, help="Seconds between intents (live 1.0, smoke 0)")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Continue the same selection from --output, or start if it does not exist.",
    )
    parser.add_argument("--output", type=Path, default=ROOT / "evals/latest_report.json")
    args = parser.parse_args()
    if args.delay is None:
        args.delay = 0.0 if args.mock_llm else 1.0
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("--delay must be finite and non-negative")
    if args.limit < 1:
        parser.error("--limit must be positive")
    with tempfile.TemporaryDirectory(prefix="twiggy-eval-") as folder:
        report = asyncio.run(run(args, Path(folder)))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if report["status"] != "complete":
        print(
            f"Partial run: {report['completed']}/{report['planned']} completed. "
            f"Retry with --resume and the same --output {args.output}",
            file=sys.stderr,
        )
        return 2
    print(markdown(report))
    return int(any(not r["task_success"] for r in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
