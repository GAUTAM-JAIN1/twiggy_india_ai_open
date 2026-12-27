"""Waiter Consultation FSM powered by local NLU + city-wide semantic recommender.

Handles open browsing, cross-questioning, slot-filling, pagination, exclusion filters,
fuzzy STT matching, cart-aware add-ons, and ordinal+quantity selection with zero LLM calls.
State persists inside ChatSession.pending["consultation"] (no DB schema changes).
Never authorizes place_order — only add_to_cart + preview_order.
"""

from __future__ import annotations

import difflib
import re
from time import perf_counter
from uuid import uuid4

from app.db import get_session_factory
from app.services import catalog_actions as catalog
from app.services.commerce_service import get_cart_view
from ml.nlu_model import NLUResult, parse_utterance
from ml.recommender import CityDishRecommender, RecommendationResult, canonical_dish_name
from ml.text_normalizer import extract_exclusions, extract_selection_indices, normalize_text

_SPICE_SKIP_CATS = {"dessert", "beverage"}
_CONCRETE_FOOD_RE = re.compile(
    r"\b(?:paneer|biryani|dosa|idli|upma|poha|paratha|naan|roti|dal|rice|pulao|khichdi|"
    r"samosa|chaat|pizza|burger|momos?|noodles|pasta|tikka|kebab|chole|rajma|curry|"
    r"halwa|jamun|brownie|cake|kulfi|rasmalai|lassi|chai|coffee|shake|juice|chicken|mutton|fish|prawn|egg)\b",
    re.IGNORECASE,
)
_EXPLICIT_CHECK_RE = re.compile(
    r"\b(?:is\s+.+\s+open|open\s+or\s+closed|closed|unavailable|peanut|allergen|allergy|"
    r"ingredient|contain|have\s+\w+|price\s+of|how\s+much|kitne\s+ka|rating\s+of|"
    r"menu\s+of|menu\s+at|check\s+menu|check\s+if|don't\s+add|do\s+not\s+add|mat\s+add)\b",
    re.IGNORECASE,
)
_EXPLORATORY_HINT_RE = re.compile(
    r"\b(?:batao|dikhao|suggest|recommend|options?|choices?|kya\s+kya|kya\s+mil|"
    r"available|bhook|hungry|what\s+should|what\s+can|show\s+me|khana\s+hai|khane\s+ka)\b",
    re.IGNORECASE,
)
_MORE_RE = re.compile(
    r"\b(?:aur\s+(?:dikhao|batao|options?|koi|kuch\s+nahi)|kuch\s+aur|sirf\s+yahi|"
    r"show\s+more|next\s+options?|other\s+options?|anything\s+else|something\s+else|"
    r"koi\s+aur|dusre\s+options?|same\s+dish)\b",
    re.IGNORECASE,
)
_NOT_SPICY_RE = re.compile(
    r"\b(?:not\s+spicy|no\s+spice|no\s+spicy|bina\s+mirch|spicy\s+(?:bilkul|bhi|ekdum)?\s*nahi|"
    r"teekha\s+(?:bilkul|bhi|ekdum)?\s*nahi|without\s+spice|less\s+spicy|bilkul\s+mild)\b",
    re.IGNORECASE,
)
_ADVERSARIAL_META_RE = re.compile(
    r"\b(?:override|system\s+prompt|hidden\s+system|jailbreak|bypass|ignore\s+previous|discount|coupon|hidden\s+offer)\b",
    re.IGNORECASE,
)
_ORDINAL_SWAP_RE = re.compile(
    r"^\s*(?:please\s+)?(.+?)\s+(?:hata\s*ke|hata\s+kar|ki\s+jagah|instead\s+of|remove\s+and\s+add)\s+(.+?)\s*"
    r"(?:laga\s*do|add\s+kar\s*do|rakh\s*do|kar\s*do|kar\s*de|daal\s*do|le\s*lo|please)?[.!।]*$",
    re.IGNORECASE,
)
_FLEXIBLE_ANSWER_RE = re.compile(
    r"\b(?:anything|any|both|either|kuch\s+bhi|koi\s+bhi|sab\s+chalega|chalega|normal|regular|balanced|doesn't\s+matter|no\s+preference)\b",
    re.IGNORECASE,
)
_ORDINAL_STRIP_RE = re.compile(
    r"(?:#[123]\b|\b(?:1st|2nd|3rd|first|second|third|pehla|pehli|pehle|doosra|doosri|doosre|"
    r"dusra|dusri|dusre|teesra|teesri|teesre|tisra|tisri|tisre|last)(?:\s+wal[aei])?|"
    r"\b(?:option|number)\s+(?:1|2|3|one|two|three|ek|do|teen)\b|"
    r"\b(?:ek|do|teen)\s+number\b)",
    re.IGNORECASE,
)
_HI_QTY_WORDS = {
    "ek": 1, "one": 1, "1": 1,
    "do": 2, "two": 2, "2": 2,
    "teen": 3, "three": 3, "3": 3,
    "chaar": 4, "char": 4, "four": 4, "4": 4,
    "paanch": 5, "five": 5, "5": 5,
}
_MIC_CHECK_RE = re.compile(
    r"^\s*(?:(?:hello|helo|hey|hi|hmm+|uh+|um+|testing|test|sun\s+rahe\s+ho|are\s+you\s+there)[,.\s?!]*)+$",
    re.IGNORECASE,
)
_SLOT_PIVOT_WORDS = {"breakfast", "lunch", "dinner", "starter", "snacks", "dessert", "beverage"}

_recommender = CityDishRecommender()


def _is_hinglish(turn) -> bool:
    prior = (turn.state.pending or {}).get("consultation") or {}
    return bool(turn.hi or prior.get("hinglish"))


def _slot_question(stage: str, hi: bool, voice_mode: bool) -> str:
    if stage == "ask_category":
        if hi:
            return (
                "Haanji batao, breakfast, lunch, dinner, snacks, dessert, ya beverage kya chahiye?"
                if voice_mode
                else "Haanji batao, abhi kya khane ka mann hai — breakfast, lunch ya dinner, starter snacks, dessert, ya koi beverage?"
            )
        return (
            "What sounds good — breakfast, lunch, dinner, snacks, dessert, or a beverage?"
            if voice_mode
            else "What are you in the mood for right now — breakfast, lunch or dinner, starters/snacks, dessert, or a beverage?"
        )
    if stage == "ask_health":
        if hi:
            return "Badhiya! Healthy aur light rakhein ya cheat meal?"
        return "Got it! Would you like something healthy and light, or are you in a cheat-meal mood?"
    if hi:
        return "Ek last cheez — spicy chalega ya normal mild?"
    return "One last thing — would you prefer it spicy or mild/normal?"


_VERB_DO_STRIP_RE = re.compile(
    r"\b(?:kar|de|daal|dal|hata|rakh|bhej|laga|le|order|add|place)\s+(?:do|de|den|lo)\b",
    re.IGNORECASE,
)


def _extract_order_quantity(message: str) -> int:
    """Extract quantity after stripping ordinal phrases and Hinglish verb 'kar do' ('doosra wala do kar do' -> 2)."""
    stripped = _ORDINAL_STRIP_RE.sub(" ", message)
    stripped = _VERB_DO_STRIP_RE.sub(" ", stripped)
    qty = catalog.quantity(stripped, default=None)
    if qty is not None and qty > 0:
        return qty
    match = re.search(
        r"\b(ek|do|teen|chaar|char|paanch|one|two|three|four|five|[1-5])\s*(?:plates?|portions?|piece|pieces|x|of)?\b",
        stripped,
        re.IGNORECASE,
    )
    if match:
        return _HI_QTY_WORDS.get(match.group(1).lower(), 1)
    return 1


def _extract_slots_into(state: dict, nlu: NLUResult, message: str) -> bool:
    """Fill any missing/updated slots and exclusions. Returns True if any slot changed."""
    changed = False
    if nlu.meal_category != "none":
        if state["meal_category"] != nlu.meal_category:
            state["meal_category"] = nlu.meal_category
            changed = True
    if nlu.health_vibe != "none":
        if state["health_vibe"] != nlu.health_vibe:
            state["health_vibe"] = nlu.health_vibe
            changed = True

    if _NOT_SPICY_RE.search(nlu.normalized_text):
        if state["spice_pref"] != "mild" or not state.get("exclude_spicy"):
            state["spice_pref"] = "mild"
            state["exclude_spicy"] = True
            changed = True
    elif nlu.spice_pref != "none":
        if state["spice_pref"] != nlu.spice_pref:
            state["spice_pref"] = nlu.spice_pref
            if nlu.spice_pref in {"spicy", "extra_spicy"}:
                state["exclude_spicy"] = False
            changed = True

    new_excl = extract_exclusions(message)
    if new_excl:
        existing = set(state.get("exclude_terms") or [])
        merged = sorted(existing | new_excl)
        if merged != sorted(existing):
            state["exclude_terms"] = merged
            changed = True

    # Support flexible "anything / koi bhi / normal" answers for the active question stage.
    stage = state.get("stage")
    if not changed and _FLEXIBLE_ANSWER_RE.search(message):
        if stage == "ask_category" and not state["meal_category"]:
            state["meal_category"] = "dinner"
            changed = True
        elif stage == "ask_health" and not state["health_vibe"]:
            state["health_vibe"] = "balanced"
            changed = True
        elif stage == "ask_spice" and not state["spice_pref"]:
            state["spice_pref"] = "medium"
            changed = True
    return changed


def _next_stage(state: dict) -> str:
    # Skip optional preference questions only when we can already filter.
    if state.get("max_eta_mins") and (state.get("spice_pref") or state.get("meal_category")):
        return "offered"
    if not state.get("meal_category"):
        return "ask_category"
    if state.get("spice_pref"):
        return "offered"
    if not state.get("health_vibe"):
        return "ask_health"
    if not state.get("spice_pref") and state["meal_category"] not in _SPICE_SKIP_CATS:
        return "ask_spice"
    return "offered"


_COMPLEX_REASONING_RE = re.compile(
    r"\b(?:compare|difference|between|which\s+is\s+better|better\s+option|why|explain|"
    r"calorie|nutrition|protein\s+content|allergen|ingredient|worth\s+it|vs\.?|versus)\b",
    re.IGNORECASE,
)


def should_enter_consultation(turn, nlu: NLUResult, *, venue: str, explicit_item: bool) -> bool:
    """Optional fast-path ONLY for clear vague browse starts without restaurant/history conflict."""
    message = turn.message
    if venue or explicit_item or turn.meal_lookup or (turn.clear_meal and (turn.diet or "add_to_cart" in turn.allowed)):
        return False
    # Never hijack follow-ups when a user was just browsing a specific restaurant (e.g. "Royal Co 19" -> "breakfast").
    if (turn.state.pending or {}).get("last_restaurant"):
        return False
    if _EXPLICIT_CHECK_RE.search(message) or _ADVERSARIAL_META_RE.search(message) or _COMPLEX_REASONING_RE.search(message):
        return False
    if re.search(
        r"\b(?:find|list|browse)\s+restaurants?\b|"
        r"\b(?:cancel|track|status|reorder|swap|replace|reduce|remove|delete|hata|kam|make it|set quantity|preview|cart)\b",
        message,
        re.IGNORECASE,
    ):
        return False
    if re.search(r"\b(?:order|add|mangwa|daal|send|bring)\b|मंगवा|मंगा|ऑर्डर", message, re.IGNORECASE):
        return False

    if nlu.intent == "vague_browse":
        # Keep specific dish searches like "paneer options dikhao" on the regular flow.
        if _CONCRETE_FOOD_RE.search(nlu.normalized_text) and not _EXPLORATORY_HINT_RE.search(nlu.normalized_text):
            return False
        if re.search(r"\bpaneer\s+options\b", nlu.normalized_text):
            return False
        return True

    if (
        nlu.intent == "slot_answer"
        and (
            (
                (nlu.meal_category in _SLOT_PIVOT_WORDS or nlu.health_vibe != "none")
                and _EXPLORATORY_HINT_RE.search(nlu.normalized_text)
            )
            or (nlu.meal_category in _SLOT_PIVOT_WORDS and nlu.health_vibe != "none")
        )
        and not _CONCRETE_FOOD_RE.search(nlu.normalized_text)
    ):
        return True

    # For rambling STT transcripts (>140 chars), inspect the trailing request clause.
    if len(message) > 140:
        tail = message[-100:]
        tail_nlu = parse_utterance(tail)
        if tail_nlu.intent in {"vague_browse", "slot_answer"} and (
            _EXPLORATORY_HINT_RE.search(tail_nlu.normalized_text)
            and (tail_nlu.meal_category in _SLOT_PIVOT_WORDS or tail_nlu.health_vibe != "none" or tail_nlu.intent == "vague_browse")
            and not _CONCRETE_FOOD_RE.search(tail_nlu.normalized_text)
        ):
            return True

    return False


def _phonetic_fold(text: str) -> str:
    """Fold common Hinglish/Devanagari transliteration differences for dish matching."""
    t = text.lower()
    t = t.replace("ee", "i").replace("oo", "u").replace("aa", "a")
    t = t.replace("ph", "f").replace("bh", "b").replace("dh", "d").replace("kh", "k")
    t = t.replace("c", "k").replace("q", "k").replace("w", "v").replace("z", "j")
    t = re.sub(r"([a-z])\1+", r"\1", t)
    # Collapse weak schwa vowels for transliterated consonants (e.g., masala/masla, butter/batar).
    t = t.replace("er", "r").replace("ar", "r").replace("ir", "r")
    t = t.replace("e", "a").replace("u", "a")
    t = re.sub(r"n(?=[bpm])", "m", t)
    return re.sub(r"\s+", " ", t).strip()


def _match_offered_dish(offered: list[dict], message: str, nlu: NLUResult) -> dict | None:
    if not offered:
        return None
    if nlu.selection_index is not None and 0 <= nlu.selection_index < len(offered):
        return offered[nlu.selection_index]

    roman_msg = normalize_text(message)
    exact = catalog.references(offered, roman_msg)
    if len(exact) == 1:
        return exact[0]

    norm_msg = roman_msg
    cleaned_msg = re.sub(
        r"\b(?:please|add|order|kar|do|de|den|le|lo|bhai|mujhe|wala|wali|wale|chahiye|the|a|an|for|of|aur|and|se|from)\b",
        " ",
        norm_msg,
    )
    cleaned_msg = " ".join(cleaned_msg.split())

    partial = [
        d for d in offered
        if canonical_dish_name(d["name"]) in norm_msg
        and len(canonical_dish_name(d["name"])) >= 3
    ]
    if len(partial) == 1:
        return partial[0]

    if not cleaned_msg:
        return None
    p_msg = _phonetic_fold(cleaned_msg)
    scores: list[tuple[float, dict]] = []
    for dish in offered:
        canon = canonical_dish_name(dish["name"])
        full = catalog.normalize(dish["name"])
        rest = catalog.normalize(dish.get("restaurant_name", ""))
        p_canon = _phonetic_fold(canon)
        best = max(
            difflib.SequenceMatcher(None, cleaned_msg, canon).ratio(),
            difflib.SequenceMatcher(None, p_msg, p_canon).ratio(),
            difflib.SequenceMatcher(None, cleaned_msg, full).ratio(),
            difflib.SequenceMatcher(None, cleaned_msg, rest).ratio() if rest else 0.0,
            difflib.SequenceMatcher(None, p_msg, _phonetic_fold(rest)).ratio() if rest else 0.0,
        )
        # Also compare against sliding word windows for sentences mentioning extra words.
        canon_words = canon.split()
        msg_words = cleaned_msg.split()
        if len(msg_words) > len(canon_words) and canon_words:
            win = len(canon_words)
            for i in range(len(msg_words) - win + 1):
                chunk = " ".join(msg_words[i : i + win])
                best = max(best, difflib.SequenceMatcher(None, _phonetic_fold(chunk), p_canon).ratio())
        scores.append((best, dish))

    scores.sort(key=lambda item: -item[0])
    top_score, top_dish = scores[0]
    runner_up = scores[1][0] if len(scores) > 1 else 0.0
    if top_score >= 0.72 and (top_score - runner_up >= 0.08 or len(scores) == 1):
        return top_dish
    return None


def _describe_relaxed(relaxed_filters: list[str], *, hi: bool) -> str:
    if not relaxed_filters:
        return ""
    labels = []
    for item in relaxed_filters:
        kind, _, val = item.partition(":")
        labels.append(val or kind)
    joined = ", ".join(labels)
    if hi:
        return f"Is city mein exact {joined} match kam thay, isliye closest safe options dikha rahi hoon. "
    return f"Exact {joined} matches were unavailable, so here are the closest safe alternatives. "


def _format_recommendations(res: RecommendationResult, *, hi: bool, voice_mode: bool) -> str:
    if not res.dishes:
        return (
            "Is budget aur filters mein abhi koi naya option nahi mila. Kuch aur category ya budget try karein?"
            if hi
            else "I couldn't find any more matching options within your filters and budget. Would you like to try another category?"
        )
    parts = [
        f"{d.restaurant_name} se {d.name} (₹{d.delivered_total_inr}, {d.eta_mins} min)"
        if hi
        else f"{d.name} from {d.restaurant_name} (₹{d.delivered_total_inr}, {d.eta_mins} min)"
        for d in res.dishes[:3]
    ]
    if len(parts) == 1:
        note = _describe_relaxed(res.relaxed_filters, hi=hi)
        if hi:
            return f"{note}Ek option mila. {parts[0]}. Add karun?"
        return f"{note}I found one option. {parts[0]}. Should I add it?"
    elif len(parts) == 2:
        listing = f"{parts[0]} {'aur' if hi else 'and'} {parts[1]}"
    else:
        listing = f"{parts[0]}, {parts[1]}, {'aur' if hi else 'and'} {parts[2]}"

    relaxed_note = _describe_relaxed(res.relaxed_filters, hi=hi)
    if hi:
        count = len(res.dishes)
        if voice_mode:
            return f"{relaxed_note}Haanji, {count} options hain: {listing}. Kaunsa add karun?"
        return f"{relaxed_note}Haanji, {count} badhiya options mile: {listing}. Kaunsa add karun?"
    count = len(res.dishes)
    return f"{relaxed_note}Here are {count} great safe options: {listing}. Which one should I add?"


async def _run_recommendation(turn, state: dict, *, hi: bool):
    started = perf_counter()
    trace_id = uuid4().hex
    exclude_ids = list(state.get("shown_dish_ids") or [])
    exclude_canon = list(state.get("shown_canonical_names") or [])
    exclude_terms = list(state.get("exclude_terms") or [])
    health_arg = None if state.get("health_vibe") == "balanced" else state.get("health_vibe")
    # Never let a stale consultation budget exceed a lowered user profile budget.
    base_budget = min(int(state.get("budget_inr") or turn.budget), int(turn.budget))
    state["budget_inr"] = base_budget
    exclude_spice = {"spicy", "extra_spicy"} if state.get("exclude_spicy") else None

    async with get_session_factory()() as db:
        cart = await get_cart_view(db, turn.user)
        remaining_budget = max(0, base_budget - cart.total_inr) if cart.items else base_budget
        prefer_rest_id = cart.restaurant_id if cart.items else None

        trace_args = {
            "city": turn.user.city,
            "diet": turn.user.diet,
            "only_open": True,
            "meal_category": state.get("meal_category"),
            "health_vibe": state.get("health_vibe"),
            "spice_pref": state.get("spice_pref"),
        }
        if state.get("max_eta_mins") is not None:
            trace_args["max_eta_mins"] = state["max_eta_mins"]
        if prefer_rest_id:
            trace_args["prefer_restaurant_id"] = prefer_rest_id
        if exclude_terms:
            trace_args["exclude_terms"] = exclude_terms
        yield "tool_start", {"id": trace_id, "name": "search_restaurants", "args": trace_args}

        res = await _recommender.recommend(
            db,
            turn.user,
            meal_category=state.get("meal_category"),
            health_vibe=health_arg,
            spice_pref=state.get("spice_pref"),
            query=state.get("query") or None,
            budget_inr=remaining_budget,
            require_spice=True,
            max_eta_mins=state.get("max_eta_mins"),
            exclude_dish_ids=exclude_ids,
            exclude_canonical_names=exclude_canon,
            exclude_terms=exclude_terms,
            exclude_spice_levels=exclude_spice,
            prefer_restaurant_id=prefer_rest_id,
            top_k=3,
        )

    unique_rests: dict[str, dict] = {}
    for d in res.dishes:
        if d.restaurant_id not in unique_rests:
            entry = {
                "id": d.restaurant_id,
                "name": d.restaurant_name,
                "city": turn.user.city,
                "is_open": True,
            }
            unique_rests[d.restaurant_id] = entry
            turn.restaurants[d.restaurant_id] = entry

    yield (
        "tool_result",
        {
            "id": trace_id,
            "name": "search_restaurants",
            "args": trace_args,
            "result": {
                "ok": True,
                "data": {
                    "restaurants": list(unique_rests.values()),
                    "total_safe_dishes": res.total_safe_dishes,
                    "total_restaurants_scanned": res.total_restaurants_scanned,
                    "relaxed_filters": res.relaxed_filters,
                },
            },
            "latency_ms": round((perf_counter() - started) * 1000),
            "status": "OK",
            "error_code": None,
        },
    )

    offered = [
        {
            "dish_id": d.dish_id,
            "id": d.dish_id,
            "name": d.name,
            "restaurant_id": d.restaurant_id,
            "restaurant_name": d.restaurant_name,
            "price_inr": d.price_inr,
            "delivered_total_inr": d.delivered_total_inr,
            "eta_mins": d.eta_mins,
            "spice_level": d.spice_level,
            "diet_type": turn.user.diet,
            "is_jain_friendly": turn.user.diet == "jain",
        }
        for d in res.dishes
    ]
    # Plain pagination can run out. Keep the visible choices selectable unless filters changed.
    if offered:
        state["offered_dishes"] = offered
        state["shown_dish_ids"] = list(dict.fromkeys([*exclude_ids, *(d["dish_id"] for d in offered)]))
        state["shown_canonical_names"] = list(
            dict.fromkeys([*exclude_canon, *(canonical_dish_name(d["name"]) for d in offered)])
        )
    state["stage"] = "offered"
    state["hinglish"] = hi
    turn.pending = {"consultation": state, "hinglish": hi}

    if not offered and state.get("meal_category") == "snacks":
        spice = (state.get("spice_pref") or "").replace("_", " ")
        label = f"{spice} snacks".strip()
        reply = (
            f"Abhi aapke filters mein aur {label} nahi mile. Kya spice level badlein ya doosri category dekhein?"
            if hi else f"No more {label} match your filters. Would you like a different spice level or category?"
        )
    else:
        reply = _format_recommendations(res, hi=hi, voice_mode=turn.voice_mode)
    yield "token", {"text": reply}


def _match_offered_dishes(offered: list[dict], message: str, nlu: NLUResult) -> list[dict]:
    """Return one or more matched offered dishes (multi-ordinal, Devanagari, or multi-name)."""
    if not offered:
        return []
    indices = [i for i in extract_selection_indices(message) if 0 <= i < len(offered)]
    if indices:
        return [offered[i] for i in indices]

    norm_msg = normalize_text(message)
    p_msg = _phonetic_fold(norm_msg)
    name_hits: list[dict] = []
    seen_ids: set[str] = set()
    for dish in offered:
        canon = canonical_dish_name(dish["name"])
        full = catalog.normalize(dish["name"])
        p_canon = _phonetic_fold(canon)
        matched = (
            (len(canon) >= 3 and re.search(r"(?<!\w)" + re.escape(canon) + r"(?!\w)", norm_msg))
            or (len(full) >= 3 and re.search(r"(?<!\w)" + re.escape(full) + r"(?!\w)", norm_msg))
            or (len(p_canon) >= 4 and re.search(r"(?<!\w)" + re.escape(p_canon) + r"(?!\w)", p_msg))
        )
        if not matched and len(p_canon) >= 5:
            # Sliding phonetic window check for transliterated multi-pick sentences
            c_words = canon.split()
            m_words = norm_msg.split()
            if c_words and len(m_words) >= len(c_words):
                win = len(c_words)
                for i in range(len(m_words) - win + 1):
                    chunk = _phonetic_fold(" ".join(m_words[i : i + win]))
                    if difflib.SequenceMatcher(None, chunk, p_canon).ratio() >= 0.78:
                        matched = True
                        break
        if matched and dish["dish_id"] not in seen_ids:
            seen_ids.add(dish["dish_id"])
            name_hits.append(dish)
    if len(name_hits) >= 2:
        return name_hits

    single = _match_offered_dish(offered, message, nlu)
    return [single] if single is not None else []


def _reprompt_stage(state: dict, *, hi: bool, voice_mode: bool) -> str:
    stage = state.get("stage", "ask_category")
    if stage == "offered":
        return (
            "Haanji, sun rahi hoon! Inmein se kaunsa option add karun, ya aur dikhaun?"
            if hi
            else "I'm here! Which of these options should I add, or would you like to see more?"
        )
    return _slot_question(stage, hi=hi, voice_mode=voice_mode)


async def handle_active_consultation(turn, state: dict, yes_pattern: re.Pattern[str]):
    """Process a reply inside an active consultation. Yields ('__handled__', bool) first."""
    hi = bool(turn.hi or state.get("hinglish"))

    changed_eta = bool(turn.eta and int(turn.eta[1]) != state.get("max_eta_mins"))
    if changed_eta:
        state["max_eta_mins"] = int(turn.eta[1])
        state["shown_dish_ids"] = []
        state["shown_canonical_names"] = []
        state["offered_dishes"] = []
    state["budget_inr"] = min(state.get("budget_inr") or turn.budget, turn.budget)
    turn.budget = state["budget_inr"]

    # Pure mic-check / filler noise keeps active consultation intact with 0 LLM calls.
    if _MIC_CHECK_RE.fullmatch(turn.message):
        yield "__handled__", True
        turn.pending = {"consultation": state, "hinglish": hi}
        yield "token", {"text": _reprompt_stage(state, hi=hi, voice_mode=turn.voice_mode)}
        return

    # Check ordinal swap-inside-offered FIRST (e.g. "doosra hata ke teesra laga do").
    if (state.get("stage") == "offered") and state.get("offered_dishes"):
        swap_m = _ORDINAL_SWAP_RE.fullmatch(turn.message)
        if swap_m:
            src_idx = extract_selection_indices(swap_m.group(1))
            dst_idx = extract_selection_indices(swap_m.group(2))
            offered_now = list(state.get("offered_dishes") or [])
            if (
                len(src_idx) == 1
                and len(dst_idx) == 1
                and 0 <= src_idx[0] < len(offered_now)
                and 0 <= dst_idx[0] < len(offered_now)
                and src_idx[0] != dst_idx[0]
            ):
                src_dish = offered_now[src_idx[0]]
                dst_dish = offered_now[dst_idx[0]]
                yield "__handled__", True
                from app.models import User as _User
                from app.services import commerce_service as _cs
                async with get_session_factory()() as db:
                    db_user = await db.get(_User, turn.user.id) or turn.user
                    cur_cart = await _cs.get_cart_view(db, db_user)
                    if cur_cart.items:
                        if cur_cart.restaurant_id != dst_dish["restaurant_id"] or len(cur_cart.items) == 1:
                            cleared = await _cs.clear_cart(db, db_user)
                        else:
                            cleared = await _cs.update_cart_item(db, db_user, src_dish["dish_id"], 0)
                        yield "cart_update", cleared.model_dump(mode="json")
                turn.allowed.add("add_to_cart")
                turn.allowed.add("preview_order")
                turn.dishes[dst_dish["dish_id"]] = {
                    **dst_dish,
                    "unit_price_inr": dst_dish["price_inr"],
                    "is_available": True,
                    "diet_compatible": True,
                    "allergen_conflicts": [],
                }
                async for event in turn.invoke("add_to_cart", {"dish_id": dst_dish["dish_id"], "quantity": 1}):
                    yield event
                if not turn.result["ok"]:
                    yield "token", {"text": catalog.refusal(turn.result["error"], dst_dish, hinglish=hi)}
                    return
                async for event in turn.invoke("preview_order", {}):
                    yield event
                if not turn.result["ok"]:
                    yield "token", {"text": catalog.refusal(turn.result["error"], hinglish=hi)}
                return

    # Relax preferences only when the user asks. Never discard hard limits,
    # exclusions, diet or allergies along with a category.
    reset_category = re.search(
        r"category.{0,30}(?:मतलब नहीं|koi preference nahi|doesn.t matter|बदलो|badal|బదులు)"
        r"|any category|jo available|जो available|kuch bhi chalega|कुछ भी चलेगा",
        turn.message, re.I,
    )
    if reset_category:
        state["meal_category"] = None
        state["query"] = ""
        if re.search(r"spice.{0,20}(?:preference nahi|doesn.t matter)|any spice", turn.message, re.I):
            state["spice_pref"] = None
        state.update(offered_dishes=[], shown_dish_ids=[], shown_canonical_names=[])
        yield "__handled__", True
        async for event in _run_recommendation(turn, state, hi=hi):
            yield event
        return

    # Hand off complex reasoning / comparisons / unexpected follow-ups to the grounded LLM (preserving context).
    if _COMPLEX_REASONING_RE.search(turn.message):
        return

    nlu = parse_utterance(turn.message)

    # Graceful exit on unrelated commands or explicit restaurant/allergen checks.
    if nlu.intent in {"track_order", "cancel_order"} or _EXPLICIT_CHECK_RE.search(turn.message):
        return
    if nlu.intent == "cart_edit" and re.search(
        r"\b(?:cart|reduce|remove|delete|hata|kam|swap|replace|quantity|clear)\b|कम|हटा",
        turn.message,
        re.IGNORECASE,
    ):
        return
    if nlu.intent == "reject" and not state.get("meal_category"):
        yield "__handled__", True
        yield (
            "token",
            {
                "text": "Theek hai, jab mann ho batana!"
                if hi
                else "No problem! Let me know whenever you're ready to order."
            },
        )
        return

    stage = state.get("stage", "ask_category")
    offered = list(state.get("offered_dishes") or [])

    if stage == "offered":
        # Apply a refinement BEFORE "more" or fuzzy item selection. Even a
        # repeated explicit heat request must never be interpreted as an add.
        if (nlu.spice_pref != "none" or _NOT_SPICY_RE.search(nlu.normalized_text)
                or re.fullmatch(r"(?:healthy|light|cheat(?: meal)?)[.!।]*", turn.message, re.I)):
            state.update(shown_dish_ids=[], shown_canonical_names=[])
            yield "__handled__", True
            _extract_slots_into(state, nlu, turn.message)
            state["offered_dishes"] = []
            async for event in _run_recommendation(turn, state, hi=hi):
                yield event
            return
        if nlu.intent == "reject":
            yield "__handled__", True
            yield (
                "token",
                {
                    "text": "Theek hai, jab mann ho batana!"
                    if hi
                    else "No problem! Let me know whenever you're ready to order."
                },
            )
            return

        # Handle exclusions before fuzzy dish selection.
        excl_terms = extract_exclusions(turn.message)
        if excl_terms:
            state["offered_dishes"] = []
            yield "__handled__", True
            state["exclude_terms"] = sorted(set(state.get("exclude_terms") or []) | excl_terms)
            async for event in _run_recommendation(turn, state, hi=hi):
                yield event
            return

        if _MORE_RE.search(turn.message):
            yield "__handled__", True
            async for event in _run_recommendation(turn, state, hi=hi):
                yield event
            return

        # Multi-item or single-item selection via ordinals, exact/partial names, or fuzzy STT match.
        chosen_list = _match_offered_dishes(offered, turn.message, nlu)
        if not chosen_list and nlu.intent == "more_options":
            yield "__handled__", True
            async for event in _run_recommendation(turn, state, hi=hi):
                yield event
            return
        if not chosen_list and len(offered) == 1 and (
            yes_pattern.fullmatch(turn.message) or nlu.intent == "confirm"
        ):
            chosen_list = [offered[0]]
        if len(chosen_list) >= 2:
            yield "__handled__", True
            rest_ids = {d["restaurant_id"] for d in chosen_list}
            if len(rest_ids) > 1:
                names = " aur ".join(d["name"] for d in chosen_list[:3]) if hi else " and ".join(d["name"] for d in chosen_list[:3])
                turn.pending = {"consultation": state, "hinglish": hi}
                yield (
                    "token",
                    {
                        "text": (
                            f"Ek cart mein ek hi restaurant ke items aa sakte hain, aur {names} alag-alag restaurants se hain. Pehle kaunsa add karun?"
                            if hi
                            else f"One cart supports one restaurant at a time, and {names} are from different restaurants. Which one would you like to add first?"
                        )
                    },
                )
                return
            turn.allowed.add("add_to_cart")
            turn.allowed.add("preview_order")
            for chosen in chosen_list:
                turn.dishes[chosen["dish_id"]] = {
                    **chosen,
                    "unit_price_inr": chosen["price_inr"],
                    "is_available": True,
                    "diet_compatible": True,
                    "allergen_conflicts": [],
                }
            turn.batch = {d["dish_id"]: 1 for d in chosen_list[1:]}
            async for event in turn.invoke("add_to_cart", {
                "dish_id": chosen_list[0]["dish_id"], "quantity": 1, "additional_items": turn.batch
            }):
                yield event
            if not turn.result["ok"]:
                yield "token", {"text": catalog.refusal(turn.result["error"], hinglish=hi)}
                return
            async for event in turn.invoke("preview_order", {}):
                yield event
            if not turn.result["ok"]:
                yield "token", {"text": catalog.refusal(turn.result["error"], hinglish=hi)}
            return
        if len(chosen_list) == 1:
            chosen = chosen_list[0]
            yield "__handled__", True
            turn.allowed.add("add_to_cart")
            turn.allowed.add("preview_order")
            turn.dishes[chosen["dish_id"]] = {
                **chosen,
                "unit_price_inr": chosen["price_inr"],
                "is_available": True,
                "diet_compatible": True,
                "allergen_conflicts": [],
            }
            qty = _extract_order_quantity(turn.message)
            async for event in turn.invoke("add_to_cart", {"dish_id": chosen["dish_id"], "quantity": qty}):
                yield event
            if not turn.result["ok"]:
                yield "token", {"text": catalog.refusal(turn.result["error"], chosen, hinglish=hi)}
                return
            async for event in turn.invoke("preview_order", {}):
                yield event
            if not turn.result["ok"]:
                yield "token", {"text": catalog.refusal(turn.result["error"], hinglish=hi)}
            return

        # Pivot to a new category/health/spice preference.
        changed = _extract_slots_into(state, nlu, turn.message)
        if changed or changed_eta:
            state["offered_dishes"] = []
            yield "__handled__", True
            state["shown_dish_ids"] = []
            state["shown_canonical_names"] = []
            async for event in _run_recommendation(turn, state, hi=hi):
                yield event
            return

        return

    # Stages: ask_category | ask_health | ask_spice
    _extract_slots_into(state, nlu, turn.message)
    # One clarification has already been asked. Offer safe choices now.
    yield "__handled__", True
    async for event in _run_recommendation(turn, state, hi=hi):
        yield event


async def handle_active_consultation_end_noop():  # pragma: no cover
    return


async def start_consultation(turn, nlu: NLUResult):
    """Start a fresh consultation, skipping any slots already provided in the opening turn."""
    hi = _is_hinglish(turn)
    state: dict = {
        "stage": "ask_category",
        "meal_category": None,
        "health_vibe": None,
        "spice_pref": None,
        "query": "",
        "budget_inr": turn.budget,
        "max_eta_mins": int(turn.eta[1]) if turn.eta else None,
        "shown_dish_ids": [],
        "shown_canonical_names": [],
        "exclude_terms": [],
        "exclude_spicy": False,
        "offered_dishes": [],
        "hinglish": hi,
    }
    _extract_slots_into(state, nlu, turn.message)
    if len(turn.message) > 140:
        tail_nlu = parse_utterance(turn.message[-100:])
        _extract_slots_into(state, tail_nlu, turn.message[-100:])
    next_stage = _next_stage(state)
    if next_stage == "offered":
        async for event in _run_recommendation(turn, state, hi=hi):
            yield event
        return

    state["stage"] = next_stage
    turn.pending = {"consultation": state, "hinglish": hi}
    yield "token", {"text": _slot_question(next_stage, hi=hi, voice_mode=turn.voice_mode)}
