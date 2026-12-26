import pytest
from app.services.agent_service import _budget


@pytest.mark.parametrize("text,expected", [
    ("भाई, तीन सौ रुपए के अंदर spicy veg snacks दिखाओ", 300),
    ("ढाई सौ तक का", 250), ("dedh sau mein", 150), ("teen sau rupaye", 300),
    ("पाँच सौ में", 500), ("२५० के अंदर", 250), ("under teen sau", 300),
    ("do samose", 800), ("make it two", 800), ("तीन सौ ग्राम", 800),
    ("confirm for ₹261", 800), ("under 30 minutes", 800),
])
def test_spoken_budgets(text, expected):
    assert _budget(text, 800) == expected
