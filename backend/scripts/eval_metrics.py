"""Reporting and cost accounting. No token counts are inferred from text."""

from collections import Counter
from datetime import date
from math import ceil
from statistics import fmean, median

from app.config import get_settings


def estimate_cost(records: list[dict]) -> float | None:
    cfg = get_settings()
    # Published list rates, USD per million input and output tokens. Sources in README.
    rates = {
        ("groq", "openai/gpt-oss-20b"): (0.17, 0.36),
        ("groq", "openai/gpt-oss-120b"): (0.33, 0.71),
        ("groq", "llama-3.1-8b-instant"): (0.05, 0.08),
        ("openrouter", "openai/gpt-4o-mini"): (0.15, 0.60),
        ("gemini", "gemini-3.8-flash"): (0.75, 3.75)
        if date.today() < date(2027, 1, 1)
        else (1.50, 7.50),
    }
    cached_rates = {
        ("groq", "openai/gpt-oss-20b"): 0.09,
        ("groq", "openai/gpt-oss-120b"): 0.17,
    }
    total = 0.0
    for record in records:
        if record.get("cost") is not None:
            record["source"] = "provider"
            total += float(record["cost"])
            continue
        prices = cfg.llm_input_usd_per_million, cfg.llm_output_usd_per_million
        cache_price = None
        if None in prices:
            key = (record.get("provider"), record.get("model"))
            prices = rates.get(key)
            cache_price = cached_rates.get(key)
        prompt, completion = record.get("prompt_tokens"), record.get("completion_tokens")
        if not prices or prompt is None or completion is None:
            return None
        record["rates_per_million"] = prices
        charge = prompt * prices[0] + completion * prices[1]
        if cache_price is not None and record.get("cached_tokens"):
            record["cached_rate_per_million"] = cache_price
            charge -= min(prompt, record["cached_tokens"]) * (prices[0] - cache_price)
        total += charge / 1_000_000
    return total


def summarize(rows):
    elapsed = sorted(r["latency_ms"] for r in rows)
    costs = [r["estimated_cost_usd"] for r in rows]
    total = None if None in costs else sum(costs)
    return {
        "intents": len(rows),
        "outcomes": dict(
            Counter(
                r.get("outcome")
                if r["task_success"] and r.get("outcome")
                else "failed"
                if not r["task_success"]
                else "passed"
                for r in rows
            )
        ),
        "task_success_pct": 100 * fmean(r["task_success"] for r in rows),
        "constraint_violations": sum(r["constraint_violation"] for r in rows),
        "avg_tool_calls": fmean(r["tool_calls_count"] for r in rows),
        "p50_latency_ms": median(elapsed),
        "p95_latency_ms": elapsed[ceil(0.95 * len(rows)) - 1],
        "total_cost_usd": total,
        "avg_cost_usd": total / len(rows) if total is not None else None,
    }


def markdown(report):
    s = report["summary"]
    total, avg = s["total_cost_usd"], s["avg_cost_usd"]

    def usd(value):
        return "unavailable" if value is None else f"${value:.8f}"

    lines = [
        f"## {report['mode']} | {s['intents']} intents",
        "",
        "| Task success | Violations | Avg tool calls | p50 ms | p95 ms | Total USD | Avg USD |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        (
            f"| {s['task_success_pct']:.2f}% | {s['constraint_violations']} | {s['avg_tool_calls']:.2f} "
            f"| {s['p50_latency_ms']:.2f} | {s['p95_latency_ms']:.2f} | {usd(total)} | {usd(avg)} |"
        ),
        "",
        "Outcomes include "
        + ", ".join(f"{n} {label.replace('_', ' ')}" for label, n in s["outcomes"].items())
        + ".",
        "",
        "## Failure Analysis",
        "",
    ]
    failures = [
        f"- **{r['id']}** ({r['category']}) — " + " · ".join(r["failures"])
        for r in report["results"]
        if r["failures"]
    ]
    return "\n".join(lines + (failures or ["No failed intents."]))
