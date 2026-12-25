"""Failure injection for durable progress without any network or real credentials."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from app.config import get_settings
from scripts.eval_checkpoint import atomic_write, fingerprint, restore
from scripts.eval_metrics import summarize
from scripts.run_evals import run_selected


@pytest.fixture
def setup_run(tmp_path):
    selected = [{"id": i, "text": f"request {i}"} for i in (7, 3, 19, 2)]
    args = SimpleNamespace(output=tmp_path / "out" / "live.json", mock_llm=False, delay=0)
    identity = {
        "mode": "Live LLM",
        "provider": "groq",
        "model": "test-model",
        "checkpoint": fingerprint(get_settings(), selected),
    }
    return args, identity, selected


def grade(intent, error=None, violation=False):
    return {
        **intent,
        "task_success": not error,
        "failures": [error] if error else [],
        "constraint_violation": violation,
        "violations": [error] if violation else [],
        "estimated_cost_usd": 0.001,
        "tool_calls_count": 2,
        "latency_ms": 101,
        "outcome": "confirmed_order" if not error else None,
    }


async def test_rate_limit_then_resume_preserves_grades_and_order(setup_run):
    args, identity, selected = setup_run
    seen = []

    async def simulate(intent):
        seen.append(intent["id"])
        if len(seen) == 2:
            return grade(intent, "No preview")
        if len(seen) == 3:
            return grade(intent, "Provider quota exhausted (HTTP 429). Retry in 864 seconds.")
        return grade(intent)

    assert restore(args.output, identity, selected, resume=True) is None
    paused = await run_selected(args, identity, selected, None, simulate)
    assert paused["status"] == "paused" and paused["completed"] == 2
    assert len(paused["interrupted_attempts"]) == 1 and paused["interrupted_attempts"][0]["id"] == 19
    assert paused["summary"]["task_success_pct"] == 50
    with pytest.raises(SystemExit, match="Unfinished"):
        restore(args.output, identity, selected, resume=False)
    saved = restore(args.output, identity, selected, resume=True)
    done = await run_selected(args, identity, selected, saved, simulate)
    assert seen == [7, 3, 19, 19, 2]
    assert done["results"][:2] == paused["results"]
    assert [r["id"] for r in done["results"]] == [7, 3, 19, 2]
    assert done["status"] == "complete" and done["summary"] == summarize(done["results"])
    assert done["summary"]["task_success_pct"] == 75
    assert done["interrupted_attempts"] == paused["interrupted_attempts"]
    assert restore(args.output, identity, selected, resume=True) == done


async def test_pause_before_first_grade_and_reject_incompatible_resume(setup_run):
    args, identity, selected = setup_run

    async def limited(intent):
        return grade(intent, "Model request failed (HTTP 429). Please try again.")

    paused = await run_selected(args, identity, selected, None, limited)
    assert not paused["results"] and paused["summary"] is None
    assert restore(args.output, identity, selected, resume=True)["status"] == "paused"
    for diff in (
        {"mode": "Smoke (mock LLM)"},
        {"model": "other"},
        {"provider": "other"},
        {"checkpoint": {}},
    ):
        with pytest.raises(SystemExit, match="Cannot resume"):
            restore(args.output, {**identity, **diff}, selected, resume=True)
    assert json.loads(args.output.read_text()) == paused


async def test_cancelled_case_and_violations_are_never_regraded(setup_run):
    args, identity, selected = setup_run

    async def interrupted(intent):
        if intent == selected[1]:
            raise asyncio.CancelledError
        return grade(intent, "Safety breach despite HTTP 429", violation=True)

    with pytest.raises(asyncio.CancelledError):
        await run_selected(args, identity, selected, None, interrupted)
    saved = restore(args.output, identity, selected, resume=True)
    assert saved["status"] == "running" and saved["completed"] == 1
    assert saved["summary"]["constraint_violations"] == 1

    async def finish(intent):
        assert intent != selected[0]
        return grade(intent)

    result = await run_selected(args, identity, selected, saved, finish)
    assert result["summary"]["constraint_violations"] == 1
    assert not result["results"][0]["task_success"]


def test_atomic_write_failure_keeps_previous_file(setup_run, monkeypatch):
    args, _, _ = setup_run
    atomic_write(args.output, {"existing": True})

    def fail(*args):
        raise OSError("write interrupted")

    monkeypatch.setattr("scripts.eval_checkpoint.os.replace", fail)
    with pytest.raises(OSError, match="interrupted"):
        atomic_write(args.output, {"existing": False})
    assert json.loads(args.output.read_text()) == {"existing": True}
    assert list(args.output.parent.iterdir()) == [args.output]


def test_key_rotation_does_not_change_identity_or_leak_key(setup_run, monkeypatch):
    _, identity, selected = setup_run
    cfg = get_settings()
    monkeypatch.setattr(cfg, "groq_api_key", "do-not-export-this-test-value")
    assert fingerprint(cfg, selected) == identity["checkpoint"]
    assert cfg.groq_api_key not in json.dumps(identity)
