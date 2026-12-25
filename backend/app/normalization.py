"""Canonical API names shared by ingestion, profile creation and catalog filters."""

import re


def allergen_key(value: str) -> str:
    key = re.sub(r"[\s_-]+", "_", value.strip().casefold())
    return {"peanut": "peanuts", "tree_nut": "tree_nuts", "egg": "eggs"}.get(key, key)


def city_key(value: str) -> str:
    key = value.strip().casefold()
    return {"bangalore": "bengaluru"}.get(key, key)
