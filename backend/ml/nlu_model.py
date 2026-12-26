"""Bilingual CPU-only NLU intent & slot classifier (English + Roman Hinglish + Devanagari)."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import joblib
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC

from ml.text_normalizer import extract_selection_index, normalize_text

logger = logging.getLogger(__name__)

NLU_ARTIFACT_PATH = Path(__file__).resolve().parent / "artifacts" / "nlu_bundle.joblib"
TIEBREAK_CONFIDENCE = 0.60

_lock = threading.Lock()
_bundle: dict[str, Pipeline] | None = None
_load_attempted = False


@dataclass(frozen=True)
class NLUResult:
    intent: str
    intent_confidence: float
    meal_category: str
    category_confidence: float
    health_vibe: str
    health_confidence: float
    spice_pref: str
    spice_confidence: float
    selection_index: int | None
    normalized_text: str


# High-precision lexical tie-breakers (used only when ML confidence is borderline or missing).
_INTENT_LEXICAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cancel_order", re.compile(r"\b(?:cancel|abort|revoke)\b.*\border\b|\border\b.*\bcancel\b")),
    ("track_order", re.compile(r"\b(?:track|kahan pahucha|status kya|where is my)\b")),
    ("more_options", re.compile(r"\b(?:aur dikhao|aur batao|show more|next options|koi aur|something else)\b")),
    ("confirm", re.compile(r"^(?:yes|haan|haanji|ok|okay|confirm|theek hai)(?:\s+(?:confirm|kar do|kar den|kar de|place order|place it|go ahead))?$")),
    ("reject", re.compile(r"^(?:no|nope|nah|nahi|rehne do|mat karo|chhodo)(?:\s+(?:chahiye|cancel that|skip it|bhai|thanks))?$")),
    ("cart_edit", re.compile(r"\b(?:reduce|decrease|kam kar|hata|hatao|remove|delete|swap|replace|make it|set quantity|clear my cart)\b")),
)
_CATEGORY_LEXICAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("breakfast", re.compile(r"\b(?:breakfast|nashta|dosa|idli|upma|poha|paratha)\b")),
    ("lunch", re.compile(r"\b(?:lunch|dopahar|rajma|thali)\b")),
    ("dinner", re.compile(r"\b(?:dinner|raat)\b")),
    ("starter", re.compile(r"\b(?:starter|starters|appetizer|tikka)\b")),
    ("snacks", re.compile(r"\b(?:snack|snacks|chaat|samosa|pakora|momos|pani puri)\b")),
    ("dessert", re.compile(r"\b(?:dessert|meetha|mithai|gulab jamun|rasmalai|kulfi|brownie|ice cream)\b")),
    ("beverage", re.compile(r"\b(?:beverage|beverages|drink|drinks|lassi|juice|chai|coffee|shake|soda)\b")),
)
_HEALTH_LEXICAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("healthy", re.compile(r"\b(?:healthy|light|salad|low calorie|high protein|diet friendly|clean meal)\b")),
    ("cheat_meal", re.compile(r"\b(?:cheat meal|cheat day|cheat|indulgent|guilty pleasure|fried|cheesy|butter loaded)\b")),
)
_SPICE_LEXICAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("extra_spicy", re.compile(r"\b(?:extra spicy|bahut teekha|zyada spicy|zyada teekha|very spicy|fiery|super hot)\b")),
    ("mild", re.compile(r"\b(?:mild|not spicy|no spice|kam teekha|halka teekha|milder|less spicy|gentle flavor)\b")),
    ("medium", re.compile(r"\b(?:medium|normal medium|moderate spice|balanced spice|thoda teekha)\b")),
    ("spicy", re.compile(r"\b(?:spicy|teekha|chatpata|masaledar)\b")),
)


def get_nlu_artifact_path() -> Path:
    return NLU_ARTIFACT_PATH


def build_nlu_head() -> Pipeline:
    """Word (1,2) + char_wb (3,5) TF-IDF features with calibrated LinearSVC."""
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
                    max_features=4000,
                ),
            ),
        ]
    )
    classifier = CalibratedClassifierCV(
        LinearSVC(class_weight="balanced", C=1.0, random_state=42),
        method="sigmoid",
        cv=5,
    )
    return Pipeline([("features", features), ("clf", classifier)])


def _load_bundle() -> dict[str, Pipeline] | None:
    global _bundle, _load_attempted
    if _load_attempted:
        return _bundle
    with _lock:
        if _load_attempted:
            return _bundle
        _load_attempted = True
        if not NLU_ARTIFACT_PATH.is_file():
            logger.warning("NLU bundle not found at %s; using lexical fallback.", NLU_ARTIFACT_PATH)
            return None
        try:
            _bundle = joblib.load(NLU_ARTIFACT_PATH)
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.warning("Failed to load NLU bundle (%s); using lexical fallback.", type(exc).__name__)
            _bundle = None
        return _bundle


def reset_nlu_cache() -> None:
    """Clear the cached NLU singleton (used by tests and after retraining)."""
    global _bundle, _load_attempted
    with _lock:
        _bundle = None
        _load_attempted = False


def _predict_head(model: Pipeline | None, text: str, default: str) -> tuple[str, float]:
    if model is None or not text:
        return default, 0.0
    probs = model.predict_proba([text])[0]
    idx = int(probs.argmax())
    return str(model.classes_[idx]), round(float(probs[idx]), 4)


def _lexical_match(text: str, rules: tuple[tuple[str, re.Pattern[str]], ...]) -> str | None:
    for label, pattern in rules:
        if pattern.search(text):
            return label
    return None


def parse_utterance(text: str) -> NLUResult:
    """Parse English, Roman Hinglish, or Devanagari utterance into intent + food slots."""
    normalized = normalize_text(text)
    selection_index = extract_selection_index(text)
    bundle = _load_bundle()

    intent, intent_conf = _predict_head(bundle.get("intent_clf") if bundle else None, normalized, "vague_browse")
    category, cat_conf = _predict_head(bundle.get("category_clf") if bundle else None, normalized, "none")
    health, health_conf = _predict_head(bundle.get("health_clf") if bundle else None, normalized, "none")
    spice, spice_conf = _predict_head(bundle.get("spice_clf") if bundle else None, normalized, "none")

    # Apply high-precision lexical tie-breakers only when ML confidence is borderline.
    if intent_conf < TIEBREAK_CONFIDENCE:
        if selection_index is not None:
            intent = "dish_pick"
        else:
            hit = _lexical_match(normalized, _INTENT_LEXICAL)
            if hit:
                intent = hit

    if cat_conf < TIEBREAK_CONFIDENCE:
        hit = _lexical_match(normalized, _CATEGORY_LEXICAL)
        if hit:
            category = hit

    if health_conf < TIEBREAK_CONFIDENCE:
        hit = _lexical_match(normalized, _HEALTH_LEXICAL)
        if hit:
            health = hit

    # A long mixed-language complaint can score 'none' even with explicit heat words.
    if spice == "none" or spice_conf < TIEBREAK_CONFIDENCE:
        hit = _lexical_match(normalized, _SPICE_LEXICAL)
        if hit:
            spice = hit

    return NLUResult(
        intent=intent,
        intent_confidence=intent_conf,
        meal_category=category,
        category_confidence=cat_conf,
        health_vibe=health,
        health_confidence=health_conf,
        spice_pref=spice,
        spice_confidence=spice_conf,
        selection_index=selection_index,
        normalized_text=normalized,
    )
