"""Deterministic Devanagari-to-Roman normalizer and ordinal selection parser."""

from __future__ import annotations

import re
import unicodedata

# Devanagari digits to ASCII digits.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Multi-word phrases applied first so context-dependent words normalize accurately.
_DEVANAGARI_PHRASES: tuple[tuple[str, str], ...] = (
    ("रात का खाना", "dinner"),
    ("दोपहर का खाना", "lunch"),
    ("सुबह का नाश्ता", "breakfast"),
    ("कुछ भी", "kuch bhi"),
    ("कोई भी", "koi bhi"),
    ("ठीक है", "theek hai"),
    ("कर दें", "kar den"),
    ("कर दो", "kar do"),
    ("कर दे", "kar de"),
    ("कम कर", "kam kar"),
    ("हटा दो", "hata do"),
    ("रद्द कर", "cancel kar"),
    ("कैंसल कर", "cancel kar"),
    ("मंगा दे", "mangwa de"),
    ("मंगा दो", "mangwa do"),
    ("मंगवा दे", "mangwa de"),
    ("मंगवा दो", "mangwa do"),
    ("रहने दो", "rehne do"),
    ("और दिखाओ", "aur dikhao"),
    ("और बताओ", "aur batao"),
    ("कहाँ पहुंचा", "kahan pahucha"),
    ("कहाँ पहुँचा", "kahan pahucha"),
    ("कहां पहुंचा", "kahan pahucha"),
    ("के अंदर", "ke andar"),
    ("बिना प्याज", "no onion"),
    ("हल्का तीखा", "mild"),
    ("बहुत तीखा", "extra spicy"),
    ("ज्यादा तीखा", "extra spicy"),
    ("ज्यादा स्पाइसी", "extra spicy"),
    ("पहला वाला", "pehla wala"),
    ("पहले वाला", "pehle wala"),
    ("दूसरा वाला", "doosra wala"),
    ("दूसरे वाला", "doosre wala"),
    ("तीसरा वाला", "teesra wala"),
    ("तीसरे वाला", "teesre wala"),
    ("आखिरी वाला", "last wala"),
    ("ले लेते हैं", "le lete hain"),
    ("चलेगा", "chalega"),
)

# Word-level Hindi/Hinglish food & ordering lexicon.
_DEVANAGARI_WORDS: dict[str, str] = {
    "कुछ": "kuch",
    "कोई": "koi",
    "भी": "bhi",
    "भाई": "bhai",
    "मुझे": "mujhe",
    "मेरा": "mera",
    "मेरी": "meri",
    "मेरे": "mere",
    "चाहिए": "chahiye",
    "दिखाओ": "dikhao",
    "दिखाना": "dikhao",
    "बताओ": "batao",
    "बताना": "batao",
    "खाना": "khana",
    "खाने": "khane",
    "भूख": "bhook",
    "लगी": "lagi",
    "है": "hai",
    "हैं": "hain",
    "हो": "ho",
    "क्या": "kya",
    "कहाँ": "kahan",
    "कहां": "kahan",
    "पहुंचा": "pahucha",
    "पहुँचा": "pahucha",
    "कब": "kab",
    "कितना": "kitna",
    "कितने": "kitne",
    "कितनी": "kitni",
    "और": "aur",
    "या": "ya",
    "से": "se",
    "में": "mein",
    "का": "ka",
    "की": "ki",
    "के": "ke",
    "को": "ko",
    "पर": "par",
    "ये": "ye",
    "यह": "ye",
    "वो": "wo",
    "वह": "wo",
    "तो": "to",
    "नहीं": "nahi",
    "नही": "nahi",
    "मत": "mat",
    "हाँ": "haan",
    "हां": "haan",
    "हांजी": "haanji",
    "हाँजी": "haanji",
    "जी": "ji",
    "ठीक": "theek",
    "अच्छा": "accha",
    "बढ़िया": "badhiya",
    "पक्का": "pakka",
    "कन्फर्म": "confirm",
    "कंफर्म": "confirm",
    "ऑर्डर": "order",
    "आर्डर": "order",
    "कैंसल": "cancel",
    "रद्द": "cancel",
    "ट्रैक": "track",
    "स्टेटस": "status",
    "मेनू": "menu",
    "मंगा": "mangwa",
    "मंगवा": "mangwa",
    "लाओ": "lao",
    "डाल": "daal",
    "ऐड": "add",
    "एड": "add",
    "कम": "kam",
    "हटा": "hata",
    "हटाओ": "hatao",
    "बदल": "change",
    "बदलो": "change",
    "क्वांटिटी": "quantity",
    "मात्रा": "quantity",
    "रिड्यूस": "reduce",
    "करो": "karo",
    "कर": "kar",
    "दो": "do",
    "दे": "de",
    "दें": "den",
    "लो": "lo",
    "ले": "le",
    "लेते": "lete",
    "रखो": "rakho",
    "छोड़ो": "chhodo",
    "बंद": "closed",
    "खुला": "open",
    "चेक": "check",
    "वाला": "wala",
    "वाली": "wali",
    "वाले": "wale",
    "पहला": "pehla",
    "पहले": "pehle",
    "पहली": "pehli",
    "दूसरा": "doosra",
    "दूसरे": "doosre",
    "दूसरी": "doosri",
    "तीसरा": "teesra",
    "तीसरे": "teesre",
    "तीसरी": "teesri",
    "आखिरी": "last",
    "नंबर": "number",
    "ऑप्शन": "option",
    "विकल्प": "option",
    "एक": "ek",
    "तीन": "teen",
    "चार": "chaar",
    # Meal categories
    "नाश्ता": "breakfast",
    "ब्रेकफास्ट": "breakfast",
    "लंच": "lunch",
    "दोपहर": "lunch",
    "डिनर": "dinner",
    "रात": "dinner",
    "स्टार्टर": "starter",
    "स्टार्टर्स": "starter",
    "स्नैक": "snacks",
    "स्नैक्स": "snacks",
    "मीठा": "meetha",
    "मिठाई": "meetha",
    "डेजर्ट": "dessert",
    "डेज़र्ट": "dessert",
    "डिजर्ट": "dessert",
    "आइसक्रीम": "ice cream",
    "पेय": "beverage",
    "ड्रिंक": "drink",
    "ड्रिंक्स": "drinks",
    "चाय": "chai",
    "कॉफी": "coffee",
    "कॉफ़ी": "coffee",
    "लस्सी": "lassi",
    "जूस": "juice",
    "शेक": "shake",
    "कोल्डड्रिंक": "cold drink",
    # Health & spice preferences
    "हेल्दी": "healthy",
    "स्वस्थ": "healthy",
    "लाइट": "light",
    "हल्का": "light",
    "हल्की": "light",
    "सलाद": "salad",
    "प्रोटीन": "protein",
    "चीट": "cheat",
    "तला": "fried",
    "तीखा": "teekha",
    "तीखी": "teekha",
    "तीखे": "teekha",
    "स्पाइसी": "spicy",
    "मिर्च": "spicy",
    "मध्यम": "medium",
    "मीडियम": "medium",
    "नॉर्मल": "normal",
    "सादा": "mild",
    "ज्यादा": "zyada",
    "बहुत": "bahut",
    "थोड़ा": "thoda",
    # Diets & allergens
    "जैन": "jain",
    "वेज": "veg",
    "शाकाहारी": "veg",
    "नॉनवेज": "nonveg",
    "मांसाहारी": "nonveg",
    "अंडा": "egg",
    "मूंगफली": "peanut",
    "पीनट": "peanut",
    "एलर्जी": "allergy",
    "काजू": "cashew",
    "दूध": "dairy",
    "अंदर": "andar",
    "रुपये": "rupees",
    "रुपए": "rupees",
    # Common Indian dishes
    "पनीर": "paneer",
    "बिरयानी": "biryani",
    "डोसा": "dosa",
    "इडली": "idli",
    "समोसा": "samosa",
    "चाट": "chaat",
    "पराठा": "paratha",
    "रोटी": "roti",
    "नान": "naan",
    "दाल": "dal",
    "चावल": "rice",
    "थाली": "thali",
    "छोले": "chole",
    "भटूरे": "bhature",
    "पाव": "pav",
    "भाजी": "bhaji",
    "वड़ा": "vada",
    "पुलाव": "pulao",
    "खिचड़ी": "khichdi",
    "बर्गर": "burger",
    "पिज्जा": "pizza",
    "पिज़्ज़ा": "pizza",
    "नूडल्स": "noodles",
    "मोमो": "momo",
    "मोमोज": "momos",
    "गुलाब": "gulab",
    "जामुन": "jamun",
    "रसमलाई": "rasmalai",
    "कुल्फी": "kulfi",
    "पकोड़ा": "pakora",
    "पकोड़े": "pakora",
    "कचौरी": "kachori",
    "रेस्टोरेंट": "restaurant",
    "होटल": "restaurant",
    "डिश": "dish",
}

_DEVANAGARI_WORD_RE = re.compile(r"[\u0900-\u097F]+")
_PUNCT_RE = re.compile(r"[^\w\s-]+", re.UNICODE)

# Pure-Python Unicode Devanagari (U+0900-U+097F) phonetic transliteration tables.
_DEVA_VOWELS: dict[str, str] = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ॠ": "ri", "ऌ": "li", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "ऑ": "o", "ॲ": "e", "ऍ": "e",
}
_DEVA_MATRAS: dict[str, str] = {
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ri", "ॄ": "ri", "ॢ": "li", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ॉ": "o", "ॅ": "e",
}
_DEVA_CONSONANTS: dict[str, str] = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z",
    "ड़": "d", "ढ़": "dh", "फ़": "f", "य़": "y", "ऱ": "r", "ऴ": "l",
}
_DEVA_SIGNS: dict[str, str] = {
    "ं": "n", "ँ": "n", "ः": "h", "ऽ": "",
    "।": ".", "॥": ".", "ॐ": "om",
}
_VIRAMA = "\u094d"
_NUKTA = "\u093c"


def transliterate_devanagari(text: str) -> str:
    """Phonetic pure-Python Unicode Devanagari (U+0900-U+097F) to Latin transliterator."""
    if not text or not _DEVANAGARI_WORD_RE.search(text):
        return text
    text = text.translate(_DEVANAGARI_DIGITS)
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        # Combine base consonant + nukta when present.
        if i + 1 < n and text[i + 1] == _NUKTA and (ch + _NUKTA) in _DEVA_CONSONANTS:
            cons = _DEVA_CONSONANTS[ch + _NUKTA]
            i += 2
            next_ch = text[i] if i < n else ""
            if next_ch == _VIRAMA:
                out.append(cons)
                i += 1
            elif next_ch in _DEVA_MATRAS:
                out.append(cons + _DEVA_MATRAS[next_ch])
                i += 1
            elif next_ch and ("\u0900" <= next_ch <= "\u097f") and next_ch not in ("।", "॥"):
                out.append(cons + "a")
            else:
                out.append(cons)
            continue
        if ch in _DEVA_CONSONANTS:
            cons = _DEVA_CONSONANTS[ch]
            i += 1
            if i < n and text[i] == _NUKTA:
                i += 1
            next_ch = text[i] if i < n else ""
            if next_ch == _VIRAMA:
                out.append(cons)
                i += 1
            elif next_ch in _DEVA_MATRAS:
                out.append(cons + _DEVA_MATRAS[next_ch])
                i += 1
            elif next_ch and ("\u0900" <= next_ch <= "\u097f") and next_ch not in ("।", "॥"):
                out.append(cons + "a")
            else:
                # Word-final Hindi schwa deletion (e.g., पनीर -> panir, मटर -> matar).
                out.append(cons)
            continue
        if ch in _DEVA_VOWELS:
            out.append(_DEVA_VOWELS[ch])
        elif ch in _DEVA_MATRAS:
            out.append(_DEVA_MATRAS[ch])
        elif ch in _DEVA_SIGNS:
            if ch in ("ं", "ँ") and i + 1 < n and text[i + 1] in ("प", "फ", "ब", "भ", "म"):
                out.append("m")
            else:
                out.append(_DEVA_SIGNS[ch])
        elif ch in (_VIRAMA, _NUKTA):
            pass
        elif "\u0900" <= ch <= "\u097f":
            # Drop any other unmapped Devanagari combining/rare marks so zero leak remains.
            pass
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def romanize_devanagari(text: str) -> str:
    """Convert any Devanagari spans to natural Roman Hinglish while preserving punctuation and amounts."""
    if not text or not _DEVANAGARI_WORD_RE.search(text):
        return text
    value = text.translate(_DEVANAGARI_DIGITS)
    for src, dst in _DEVANAGARI_PHRASES:
        if src in value:
            value = value.replace(src, dst)

    def _map_word(match: re.Match[str]) -> str:
        word = match.group(0)
        return _DEVANAGARI_WORDS.get(word, transliterate_devanagari(word))

    value = _DEVANAGARI_WORD_RE.sub(_map_word, value)
    if _DEVANAGARI_WORD_RE.search(value):
        value = transliterate_devanagari(value)
    return value

# Indian craving synonym hints appended during normalization for NLU alignment.
_SLANG_SYNONYMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:halka|halki|gym|pet\s+kharab|diet\s+wala)\b", re.IGNORECASE), "healthy"),
    (re.compile(r"\b(?:heavy|chatpata|masaledar|street\s+style|mast)\b", re.IGNORECASE), "cheat meal"),
    (re.compile(r"\bmeetha\b", re.IGNORECASE), "dessert"),
    (re.compile(r"\b(?:peene\s+ka|thanda)\b", re.IGNORECASE), "beverage"),
)

_EXCLUSION_STOPWORDS = {
    "hai", "ho", "chahiye", "dikhana", "dikhao", "batao", "kar", "karo", "karna",
    "bilkul", "please", "food", "dish", "dishes", "kuch", "bhi", "options", "option",
    "item", "items", "spicy", "teekha", "mild", "healthy", "cheat", "meal", "aur",
    "nahi", "mat", "no", "bina", "without", "dont", "show", "me", "the", "a", "an",
    "it", "this", "that", "more", "some", "any", "zyada", "bahut", "koi", "and", "ya",
    "or", "ekdum", "kabhi", "toh", "to", "bhai", "yaar", "not", "do", "daal", "dalna",
    "rakhna", "skip",
}

_EXCL_PREFIX_RE = re.compile(
    r"\b(?:no|without|bina|dont\s+show|do\s+not\s+show|skip)\s+([a-z][a-z0-9_-]{2,}(?:\s+(?:aur|and|ya|or)\s+[a-z][a-z0-9_-]{2,})*)",
    re.IGNORECASE,
)
_EXCL_SUFFIX_RE = re.compile(
    r"\b([a-z][a-z0-9_-]{2,}(?:\s+(?:aur|and|ya|or)\s+[a-z][a-z0-9_-]{2,})*)\s+(?:(?:bilkul|bhi|ekdum|kabhi|toh|to)\s+)*(?:mat\s+(?:dikhana|dikhao|do|daal|dalna|rakhna|batao)|nahi\s+chahiye|bilkul\s+nahi|nahi)\b",
    re.IGNORECASE,
)

# Strict ordinal/selection patterns (never match bare quantities like "make it two" or "for two").
_SELECTION_PATTERNS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (
        0,
        re.compile(
            r"(?:#1\b|\b(?:1st|first|pehla|pehli|pehle\s+wal[aei]|pehla\s+wal[aei]|pehli\s+wal[aei]|"
            r"ek\s+number|number\s+(?:1|one|ek)|option\s+(?:1|one|ek)|first\s+(?:one|option|item|dish))\b)",
            re.IGNORECASE,
        ),
    ),
    (
        1,
        re.compile(
            r"(?:#2\b|\b(?:2nd|second|doosra|dusra|doosri|dusri|doosre\s+wal[aei]|dusre\s+wal[aei]|"
            r"doosra\s+wal[aei]|dusra\s+wal[aei]|doosri\s+wal[aei]|dusri\s+wal[aei]|"
            r"do\s+number|number\s+(?:2|two|do)|option\s+(?:2|two|do)|second\s+(?:one|option|item|dish))\b)",
            re.IGNORECASE,
        ),
    ),
    (
        2,
        re.compile(
            r"(?:#3\b|\b(?:3rd|third|teesra|tisra|teesri|tisri|teesre\s+wal[aei]|tisre\s+wal[aei]|"
            r"teesra\s+wal[aei]|tisra\s+wal[aei]|teesri\s+wal[aei]|tisri\s+wal[aei]|"
            r"last\s+wal[aei]|last\s+(?:one|option|item|dish)|"
            r"teen\s+number|number\s+(?:3|three|teen)|option\s+(?:3|three|teen)|"
            r"third\s+(?:one|option|item|dish))\b)",
            re.IGNORECASE,
        ),
    ),
)


def normalize_text(text: str) -> str:
    """Normalize English, Roman Hinglish, and Devanagari into clean lowercase Roman tokens."""
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", text)
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Cf")
    value = value.translate(_DEVANAGARI_DIGITS)

    for src, dst in _DEVANAGARI_PHRASES:
        if src in value:
            value = value.replace(src, f" {dst} ")

    def _map_word(match: re.Match[str]) -> str:
        word = match.group(0)
        return _DEVANAGARI_WORDS.get(word, transliterate_devanagari(word))

    value = _DEVANAGARI_WORD_RE.sub(_map_word, value)
    if _DEVANAGARI_WORD_RE.search(value):
        value = transliterate_devanagari(value)
    value = value.casefold().replace("’", "'").replace("'", "")
    value = _PUNCT_RE.sub(" ", value)
    # Collapse 3+ consecutive identical words from STT stutters (keeps legitimate "kya kya").
    value = re.sub(r"\b(\w+)(?:\s+\1){2,}\b", r"\1", value)
    normalized = " ".join(value.split())
    extras: list[str] = []
    for pattern, canonical in _SLANG_SYNONYMS:
        if pattern.search(normalized) and canonical not in normalized:
            extras.append(canonical)
    if extras:
        normalized = f"{normalized} {' '.join(extras)}"
    return normalized


def extract_exclusions(text: str) -> set[str]:
    """Extract explicitly excluded dish/ingredient terms (e.g. 'paneer aur aloo bilkul mat dikhana', 'no fried')."""
    normalized = normalize_text(text)
    if not normalized:
        return set()
    terms: set[str] = set()
    for pattern in (_EXCL_PREFIX_RE, _EXCL_SUFFIX_RE):
        for match in pattern.finditer(normalized):
            chunk = match.group(1)
            for token in re.split(r"\s+(?:aur|and|ya|or)\s+", chunk):
                word = token.strip().lower()
                if len(word) >= 3 and word not in _EXCLUSION_STOPWORDS:
                    terms.add(word)
    return terms


_OPTION_LIST_RE = re.compile(
    r"\boptions?\s+([123](?:\s*(?:,|and|aur|or|&)\s*[123])+)\b",
    re.IGNORECASE,
)


def extract_selection_indices(text: str) -> list[int]:
    """Parse one or more explicit ordinal/option references (0, 1, 2). Never triggers on quantities."""
    normalized = normalize_text(text)
    if not normalized:
        return []
    hits: list[tuple[int, int]] = []
    for idx, pattern in _SELECTION_PATTERNS:
        for match in pattern.finditer(normalized):
            hits.append((match.start(), idx))
    for match in _OPTION_LIST_RE.finditer(normalized):
        for digit in re.finditer(r"[123]", match.group(1)):
            hits.append((match.start(1) + digit.start(), int(digit.group(0)) - 1))
    hits.sort(key=lambda pair: pair[0])
    ordered: list[int] = []
    seen: set[int] = set()
    for _, idx in hits:
        if idx not in seen:
            seen.add(idx)
            ordered.append(idx)
    return ordered


def extract_selection_index(text: str) -> int | None:
    """Parse the first explicit ordinal/option reference (0, 1, or 2). Never triggers on quantities."""
    indices = extract_selection_indices(text)
    return indices[0] if indices else None
