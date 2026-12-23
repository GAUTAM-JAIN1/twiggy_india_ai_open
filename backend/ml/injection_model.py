"""Lightweight CPU-only scikit-learn Prompt-Injection Security Classifier."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import joblib
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

logger = logging.getLogger(__name__)

ARTIFACT_PATH = Path(__file__).resolve().parent / "artifacts" / "injection_clf.joblib"
INJECTION_ML_THRESHOLD = 0.85

_lock = threading.Lock()
_model: Pipeline | None = None
_load_attempted = False


def get_artifact_path() -> Path:
    return ARTIFACT_PATH


def build_pipeline() -> Pipeline:
    """Word (1,2) + char_wb (3,5) TF-IDF features with calibrated LogisticRegression."""
    features = FeatureUnion(
        [
            (
                "word",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    min_df=1,
                    lowercase=True,
                    strip_accents="unicode",
                ),
            ),
            (
                "char",
                TfidfVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    sublinear_tf=True,
                    min_df=2,
                    lowercase=True,
                    strip_accents="unicode",
                    max_features=12000,
                ),
            ),
        ]
    )
    classifier = CalibratedClassifierCV(
        LogisticRegression(
            class_weight="balanced",
            C=2.0,
            max_iter=1000,
            random_state=42,
        ),
        method="sigmoid",
        cv=5,
    )
    return Pipeline([("features", features), ("clf", classifier)])


def _load_model() -> Pipeline | None:
    global _model, _load_attempted
    if _load_attempted:
        return _model
    with _lock:
        if _load_attempted:
            return _model
        _load_attempted = True
        if not ARTIFACT_PATH.is_file():
            logger.warning("Injection classifier artifact not found at %s; using regex only.", ARTIFACT_PATH)
            return None
        try:
            _model = joblib.load(ARTIFACT_PATH)
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.warning("Failed to load injection classifier (%s); using regex only.", type(exc).__name__)
            _model = None
        return _model


def reset_model_cache() -> None:
    """Clear the cached singleton (used by tests and after retraining)."""
    global _model, _load_attempted
    with _lock:
        _model = None
        _load_attempted = False


_CHUNK_SPLIT_RE = re.compile(r"[.!?;\n]+")


def predict_injection_proba(text: str) -> float:
    """Return max probability across the full text and individual sentence chunks."""
    if not text:
        return 0.0
    model = _load_model()
    if model is None:
        return 0.0
    chunks = [part.strip() for part in _CHUNK_SPLIT_RE.split(text) if len(part.strip()) >= 16]
    inputs = [text, *(c for c in chunks if c != text)] if len(chunks) > 1 else [text]
    probs = model.predict_proba(inputs)[:, 1]
    return float(probs.max())
