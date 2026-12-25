from __future__ import annotations

from typing import Literal

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
SpiceLevel = Literal["mild", "medium", "spicy", "extra_spicy"]
OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]
