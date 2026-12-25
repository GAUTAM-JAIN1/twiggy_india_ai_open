"""Dataset-agnostic culinary feature tagger for dishes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

HealthVibe = Literal["healthy", "cheat_meal", "balanced"]

_CATEGORY_PATTERNS: dict[str, re.Pattern[str]] = {
    "breakfast": re.compile(
        r"\b(?:idli|dosa|upma|poha|paratha|omelette|omelet|uttapam|appam|puttu|pesarattu|"
        r"pongal|dhokla|khandvi|khakhra|thepla|misal|vada\s+pav|bhel|sabudana|toast|"
        r"pancake|waffle|porridge|granola|oats|muesli|smoothie\s+bowl|bagel|croissant|"
        r"bun\s+maska|sheera|medu\s+vada|vada|idiyappam|breakfast|tiffin)\b",
        re.IGNORECASE,
    ),
    "starter": re.compile(
        r"\b(?:tikka|tikki|kebab|kabab|seekh|galouti|pakora|pakoda|bhajiya|samosa|kachori|"
        r"manchurian|spring\s+roll|dim\s+sum|bao|falafel|hummus|momos?|dumplings?|cutlet|"
        r"chaat|fries|wings|poppers|bruschetta|nachos|tacos?|quesadilla|tandoori|skewers?|"
        r"lollipop|65|soup|shorba|salad|dhokla|khandvi|vada\s+pav|starter|appetizer|platter)\b",
        re.IGNORECASE,
    ),
    "snacks": re.compile(
        r"\b(?:samosa|chaat|pani\s+puri|dahi\s+puri|sev\s+puri|bhel|vada\s+pav|pav\s+bhaji|"
        r"kachori|pakora|pakoda|rolls?|wraps?|frankie|puff|sandwich|burger|fries|momos?|"
        r"dim\s+sum|bao|falafel|hummus|cutlet|tikki|kebab|seekh|galouti|maggi|noodles|pizza|"
        r"tacos?|quesadilla|bruschetta|nachos|garlic\s+bread|sliders?|khaman|dhokla|khandvi|"
        r"chips|snack|street\s+food|puri|papdi|bhatura|kulcha)\b",
        re.IGNORECASE,
    ),
    "lunch": re.compile(
        r"\b(?:biryani|thali|pulao|rice|khichdi|dal|dal\s+baati|churma|litti|curry|masala|"
        r"paneer|korma|rajma|chole|kadhi|sambar|rasam|roti|naan|kulcha|bhakri|phulka|bowl|"
        r"pasta|noodles|fried\s+rice|ramen|sushi|shawarma|burrito|risotto|lasagna|pad\s+thai|"
        r"teriyaki|pho|sabzi|bharta|kofta|stew|gravy|combo|chettinad|makhani|palak|vindaloo|"
        r"xacuti|butter\s+chicken|chicken|mutton|fish|prawn|seafood|lunch|meal)\b",
        re.IGNORECASE,
    ),
    "dinner": re.compile(
        r"\b(?:biryani|thali|pulao|rice|khichdi|dal|dal\s+baati|churma|litti|curry|masala|"
        r"paneer|korma|rajma|chole|kadhi|sambar|rasam|roti|naan|kulcha|bhakri|phulka|bowl|"
        r"pasta|noodles|fried\s+rice|ramen|sushi|shawarma|burrito|risotto|lasagna|pad\s+thai|"
        r"teriyaki|pho|pizza|burger|sabzi|bharta|kofta|stew|gravy|tandoori|kebab|kabab|"
        r"chettinad|makhani|palak|vindaloo|xacuti|butter\s+chicken|chicken|mutton|fish|prawn|"
        r"seafood|dinner|meal)\b",
        re.IGNORECASE,
    ),
    "dessert": re.compile(
        r"\b(?:halwa|gulab\s+jamun|jamun|kheer|brownie|cake|pastry|ice\s+cream|gelato|kulfi|"
        r"rasmalai|rasgulla|payasam|jalebi|laddu|ladoo|barfi|burfi|mysore\s+pak|shrikhand|"
        r"basundi|rabri|falooda|pudding|mousse|tart|pie|cookie|doughnut|donut|macaron|"
        r"sundae|tiramisu|cheesecake|mithai|sweet|phirni|shahi\s+tukda|modak|sandesh|"
        r"malpua|ghevar|dessert|chocolat\w*|sorbet|waffle|custard|chikki)\b",
        re.IGNORECASE,
    ),
    "beverage": re.compile(
        r"\b(?:lassi|chai|tea|coffee|kaapi|milkshake|shake|juice|mojito|cold\s+brew|"
        r"smoothie|buttermilk|chaas|soda|sharbat|cooler|lemonade|nimbu\s+pani|shikanji|"
        r"jaljeera|aam\s+panna|kokum|thandai|badam\s+milk|kesar\s+milk|kombucha|boba|"
        r"matcha|espresso|latte|cappuccino|frappe|drink|beverage|hot\s+chocolate|"
        r"sol\s+kadhi|iced\s+tea|filter\s+coffee|cold\s+coffee)\b",
        re.IGNORECASE,
    ),
}

_HEALTHY_CUES = re.compile(
    r"\b(?:steamed|poached|idli|upma|poha|soup|clear\s+soup|shorba|salad|grilled|boil\w*|"
    r"roasted|dal(?!\s+(?:baati|bati|makhani|fry|tadka))|khichdi|roti|phulka|bhakri|buttermilk|chaas|sol\s+kadhi|tandoori|"
    r"sprouts?|quinoa|millets?|oats|tofu|raita|curd|yogurt|sambar|rasam|appam|pesarattu|"
    r"pongal|dhokla|hummus|pho|satvik|sattvik|clear|baked|fresh|juice|light|healthy|vegan|"
    r"low[- ]calorie|gluten[- ]free|coconut\s+water|lemon|lime|mint|stir[- ]?fry|palak|"
    r"spinach|moong|ragi|jowar|diet|protein|plain)\b",
    re.IGNORECASE,
)

_CHEAT_CUES = re.compile(
    r"\b(?:fried|deep[- ]fried|crispy|bhature|bhatura|chole|butter|cream|creamy|cheese|cheesy|"
    r"biryani|pulao|halwa|gulab\s+jamun|jamun|jalebi|laddu|ladoo|barfi|burfi|brownie|cake|"
    r"pastry|pizza|pasta|burger|fries|loaded|double|triple|glazed|milkshake|shake|"
    r"ice\s+cream|kulfi|gelato|malai|korma|kofta|makhani|shahi|kadai|kadhai|lababdar|ghee|"
    r"rabri|rasmalai|rasgulla|payasam|pakora|pakoda|samosa|kachori|vada|vada\s+pav|misal|"
    r"litti|dal\s+baati|chaat|puri|pav\s+bhaji|chole\s+bhature|nachos|shawarma|waffle|"
    r"pancake|fudge|chocolate|truffle|cheesecake|tiramisu|sundae|donut|doughnut|mayo|"
    r"schezwan|manchurian|noodles|fried\s+rice|tikka\s+masala|sweet|mithai|falooda|"
    r"kulcha|naan|paratha|kheer|malpua|ghevar|shahi\s+tukda)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DishFeatures:
    categories: frozenset[str]
    health_vibe: HealthVibe
    health_score: float
    search_text: str


def tag_dish(
    *,
    name: str,
    cuisine: str = "",
    description: str = "",
    spice_level: str = "medium",
    spice_score: int | None = None,
    price_inr: int = 0,
    prep_time_mins: int = 20,
) -> DishFeatures:
    """Compute structured categories and health score for any dish purely from metadata."""
    name_cuisine = f"{name} {cuisine}".strip()
    full_text = f"{name} {cuisine} {description}".strip()
    cuisine_lower = cuisine.strip().lower()

    categories: set[str] = set()
    for cat, pattern in _CATEGORY_PATTERNS.items():
        if pattern.search(name_cuisine):
            categories.add(cat)

    # Secondary check on description only if name+cuisine didn't yield anything.
    if not categories and description:
        for cat, pattern in _CATEGORY_PATTERNS.items():
            if pattern.search(description):
                categories.add(cat)

    # Cuisine-level guard so desserts/beverages aren't misclassified as savory meals.
    if "dessert" in cuisine_lower or "sweet" in cuisine_lower or "bakery" in cuisine_lower:
        categories.add("dessert")
        if not re.search(r"\b(?:curry|biryani|dal|thali|rice|roti|naan)\b", name, re.IGNORECASE):
            categories.discard("lunch")
            categories.discard("dinner")
    if "beverage" in cuisine_lower or "drink" in cuisine_lower or "juice" in cuisine_lower:
        categories.add("beverage")
        categories.discard("lunch")
        categories.discard("dinner")
    if "street food" in cuisine_lower or "chaat" in cuisine_lower:
        categories.add("snacks")

    if not categories:
        categories = {"lunch", "dinner"}

    healthy_hits = len(_HEALTHY_CUES.findall(full_text))
    cheat_hits = len(_CHEAT_CUES.findall(full_text))

    score = 0.50 + 0.16 * min(healthy_hits, 4) - 0.18 * min(cheat_hits, 4)
    if "dessert" in categories and healthy_hits == 0:
        score = min(score, 0.28)
    if "healthy" in cuisine_lower:
        score += 0.20
    if spice_score is not None and spice_score <= 1:
        score += 0.04
    elif spice_level == "mild":
        score += 0.04
    if price_inr > 0 and prep_time_mins <= 12 and "healthy" in cuisine_lower:
        score += 0.03

    health_score = round(max(0.0, min(1.0, score)), 4)
    if health_score >= 0.62:
        vibe: HealthVibe = "healthy"
    elif health_score <= 0.38:
        vibe = "cheat_meal"
    else:
        vibe = "balanced"

    tags_text = " ".join(sorted(categories)) + f" {vibe} {spice_level}"
    search_text = f"{name} {cuisine} {tags_text}".strip()
    return DishFeatures(
        categories=frozenset(categories),
        health_vibe=vibe,
        health_score=health_score,
        search_text=search_text,
    )
