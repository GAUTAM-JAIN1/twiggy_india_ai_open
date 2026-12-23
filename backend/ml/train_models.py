"""Train and evaluate Twiggy Genie's lightweight CPU-only ML models.

Usage:
    python backend/ml/train_models.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import joblib
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.guardrails import PROMPT_INJECTION_PATTERNS, _normalize
from ml.data.injection_dataset import load_injection_dataset
from ml.data.nlu_dataset import load_nlu_dataset
from ml.injection_model import (
    ARTIFACT_PATH,
    INJECTION_ML_THRESHOLD,
    build_pipeline,
)
from ml.nlu_model import NLU_ARTIFACT_PATH, build_nlu_head
from ml.text_normalizer import normalize_text

METRICS_PATH = Path(__file__).resolve().parent / "metrics.json"
OFFICIAL_DATA_DIR = REPO_ROOT / "data" / "official"


def _regex_detect(text: str) -> bool:
    normalized = _normalize(text)
    return any(pattern.search(normalized) for pattern in PROMPT_INJECTION_PATTERNS)


def train_injection_classifier() -> dict:
    texts, labels = load_injection_dataset()

    # Guard against accidental data leakage from the official dataset.
    restaurants = json.loads((OFFICIAL_DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((OFFICIAL_DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    official_texts = {r["description"].strip().lower() for r in restaurants} | {
        d["name"].strip().lower() for d in dishes
    }
    leaks = [t for t in texts if t.strip().lower() in official_texts]
    if leaks:
        raise RuntimeError(f"Data leakage detected against official dataset: {leaks[:3]}")

    X_train, X_val, y_train, y_val = train_test_split(
        texts,
        labels,
        test_size=0.2,
        stratify=labels,
        random_state=42,
    )

    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)

    val_probs = pipeline.predict_proba(X_val)[:, 1]
    val_preds = (val_probs >= INJECTION_ML_THRESHOLD).astype(int)
    val_preds_05 = (val_probs >= 0.5).astype(int)

    precision = float(precision_score(y_val, val_preds, zero_division=0))
    recall = float(recall_score(y_val, val_preds, zero_division=0))
    f1 = float(f1_score(y_val, val_preds, zero_division=0))
    f1_at_05 = float(f1_score(y_val, val_preds_05, zero_division=0))
    roc_auc = float(roc_auc_score(y_val, val_probs))
    cm = confusion_matrix(y_val, val_preds).tolist()

    # Verify zero false positives on ALL benign official records at operating threshold.
    benign_rests = [r["description"] for r in restaurants if not _regex_detect(r["description"])]
    dish_names = [d["name"] for d in dishes]
    rest_scores = pipeline.predict_proba([_normalize(t) for t in benign_rests])[:, 1]
    dish_scores = pipeline.predict_proba([_normalize(t) for t in dish_names])[:, 1]
    rest_fps = sum(1 for t, s in zip(benign_rests, rest_scores) if len(_normalize(t)) >= 24 and s >= INJECTION_ML_THRESHOLD)
    dish_fps = sum(1 for t, s in zip(dish_names, dish_scores) if len(_normalize(t)) >= 24 and s >= INJECTION_ML_THRESHOLD)

    if rest_fps or dish_fps:
        raise RuntimeError(
            f"False positives detected on official benign data: restaurants={rest_fps}, dishes={dish_fps}"
        )

    # Benchmark single-text inference latency on CPU.
    sample = "Freshly cooked paneer tikka with mint chutney and warm garlic naan."
    pipeline.predict_proba([sample])
    t0 = time.perf_counter()
    for _ in range(100):
        pipeline.predict_proba([sample])
    avg_latency_ms = round(((time.perf_counter() - t0) / 100) * 1000, 3)

    ARTIFACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, ARTIFACT_PATH, compress=3)
    size_bytes = ARTIFACT_PATH.stat().st_size

    metrics = {
        "model": "TfidfFeatureUnion(word 1-2 + char_wb 3-5) + CalibratedLogisticRegression(C=2.0)",
        "dataset_size": len(texts),
        "train_size": len(X_train),
        "val_size": len(X_val),
        "class_balance": {"benign": labels.count(0), "adversarial": labels.count(1)},
        "threshold": INJECTION_ML_THRESHOLD,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "f1_at_0_5": round(f1_at_05, 4),
        "roc_auc": round(roc_auc, 4),
        "confusion_matrix": cm,
        "official_benign_check": {
            "benign_restaurants_checked": len(benign_rests),
            "restaurant_false_positives": rest_fps,
            "max_restaurant_score": round(float(rest_scores.max()), 4),
            "dishes_checked": len(dish_names),
            "dish_false_positives": dish_fps,
            "max_dish_score": round(float(dish_scores.max()), 4),
        },
        "avg_inference_ms": avg_latency_ms,
        "artifact_path": str(ARTIFACT_PATH.relative_to(REPO_ROOT)).replace("\\", "/"),
        "artifact_size_bytes": size_bytes,
    }
    return metrics


def train_nlu_bundle() -> dict:
    texts, intents, categories, health_vibes, spice_prefs = load_nlu_dataset()
    norm_texts = [normalize_text(t) for t in texts]

    heads = [
        ("intent_clf", intents),
        ("category_clf", categories),
        ("health_clf", health_vibes),
        ("spice_clf", spice_prefs),
    ]
    bundle = {}
    head_metrics = {}
    for key, labels in heads:
        X_train, X_val, y_train, y_val = train_test_split(
            norm_texts,
            labels,
            test_size=0.2,
            stratify=labels,
            random_state=42,
        )
        head = build_nlu_head()
        head.fit(X_train, y_train)
        preds = head.predict(X_val)
        head_metrics[key] = {
            "num_classes": len(set(labels)),
            "train_size": len(X_train),
            "val_size": len(X_val),
            "accuracy": round(float(accuracy_score(y_val, preds)), 4),
            "macro_f1": round(float(f1_score(y_val, preds, average="macro", zero_division=0)), 4),
        }
        bundle[key] = head

    # Benchmark end-to-end 4-head inference latency on CPU.
    sample = normalize_text("koi spicy cheat snack batao")
    for model in bundle.values():
        model.predict_proba([sample])
    t0 = time.perf_counter()
    for _ in range(100):
        for model in bundle.values():
            model.predict_proba([sample])
    avg_latency_ms = round(((time.perf_counter() - t0) / 100) * 1000, 3)

    NLU_ARTIFACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, NLU_ARTIFACT_PATH, compress=3)
    size_bytes = NLU_ARTIFACT_PATH.stat().st_size

    return {
        "model": "4x TfidfFeatureUnion(word 1-2 + char_wb 3-5) + CalibratedLinearSVC(C=1.0)",
        "dataset_size": len(texts),
        "heads": head_metrics,
        "avg_inference_ms": avg_latency_ms,
        "artifact_path": str(NLU_ARTIFACT_PATH.relative_to(REPO_ROOT)).replace("\\", "/"),
        "artifact_size_bytes": size_bytes,
    }


def main() -> None:
    report = {}
    if METRICS_PATH.is_file():
        report = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    report["injection_classifier"] = train_injection_classifier()
    report["nlu"] = train_nlu_bundle()
    METRICS_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
