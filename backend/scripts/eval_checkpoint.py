"""Durable, resumable per-intent reports. No credentials or temp database paths."""

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from scripts.eval_metrics import summarize


def atomic_write(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # The temporary file must be on the destination volume, and closed before
    # replacement on Windows. An interrupted write leaves the last report intact.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def fingerprint(settings, selected):
    # Rotating provider credentials and adjusting pacing are safe between attempts.
    paths = [
        settings.resolved_restaurants_path(),
        settings.resolved_dishes_path(),
        settings.resolved_intents_path(),
    ]
    return {
        "version": 1,
        "selected_ids": [r["id"] for r in selected],
        "source_sha256": [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths],
        "settings": settings.model_dump(
            mode="json",
            include={
                "high_value_order_threshold_inr",
                "confirmation_ttl_seconds",
                "delivery_avg_speed_kmh",
                "delivery_pickup_buffer_mins",
                "gst_rate",
                "base_delivery_fee_inr",
                "free_delivery_threshold_inr",
                "per_km_delivery_fee_inr",
                "llm_input_usd_per_million",
                "llm_output_usd_per_million",
            },
        ),
    }


def restore(path, identity, selected, *, resume):
    if not path.exists():
        return None
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise TypeError("expected a JSON report")
        if not resume:
            if saved.get("status") in {"running", "paused"}:
                raise SystemExit(
                    f"Unfinished checkpoint at {path}. Use --resume or choose a new --output."
                )
            return None
        for key, value in identity.items():
            if saved[key] != value:
                raise ValueError(f"{key} differs from the requested run")
        rows = saved["results"]
        if not isinstance(rows, list) or len(rows) > len(selected):
            raise ValueError("invalid result count")
        if saved["completed"] != len(rows) or saved["planned"] != len(selected):
            raise ValueError("checkpoint counts do not match results")
        allowed = {"complete"} if len(rows) == len(selected) else {"running", "paused"}
        if saved["status"] not in allowed:
            raise ValueError("checkpoint status does not match results")
        for row, intent in zip(rows, selected, strict=False):
            if any(row[k] != v for k, v in intent.items()):
                raise ValueError("unexpected, duplicate or out-of-order intent")
            success = not row["failures"] and not row["violations"]
            violation = bool(row["violations"])
            if row["task_success"] is not success or row["constraint_violation"] is not violation:
                raise ValueError("inconsistent grade")
        if saved["summary"] != (summarize(rows) if rows else None):
            raise ValueError("summary does not match saved grades")
        attempts = saved["interrupted_attempts"]
        if not isinstance(attempts, list):
            raise TypeError("invalid attempt history")
        return saved
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise SystemExit(
            f"Cannot resume {path}: {exc}. Use the original settings or a new --output."
        ) from exc


def checkpoint(path, identity, rows, attempts, delay, *, paused=False):
    total = len(identity["checkpoint"]["selected_ids"])
    status = "paused" if paused else "complete" if len(rows) == total else "running"
    report = {
        **identity,
        "generated_at": datetime.now(UTC).isoformat(),
        "delay_seconds": delay,
        "status": status,
        "completed": len(rows),
        "planned": total,
        "summary": summarize(rows) if rows else None,
        "results": rows,
        "interrupted_attempts": attempts,
    }
    atomic_write(path, report)
    return report
