from __future__ import annotations

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.config import Settings


def test_production_rejects_placeholder_signing_keys():
    for key in ("", "short", "replace-with-a-random-secret-at-deploy", "dev-only-" + "x" * 32):
        with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
            Settings(app_env="production", jwt_secret_key=key)



@pytest.mark.asyncio
async def test_profile_validation_rejects_malformed_allergens_and_long_password(client):
    profile = {"city": "Pune", "diet": "veg", "allergens": "peanut", "budget": 500}
    assert (await client.post("/api/eval/token", json=profile)).status_code == 422
    signup = {"city": "Pune", "name": "Demo", "email": "demo@example.com", "password": "é" * 37}
    assert (await client.post("/api/auth/signup", json=signup)).status_code == 422


@pytest.mark.asyncio
async def test_eval_token_contract_creates_isolated_user(client: AsyncClient) -> None:
    payload = {
        "diet": "jain",
        "allergens": ["Peanuts", "dairy"],
        "city": "Bengaluru",
        "budget": 500,
    }
    resp = await client.post("/api/eval/token", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert "token" in body and isinstance(body["token"], str) and len(body["token"]) > 20

    headers = {"Authorization": f"Bearer {body['token']}"}
    me_resp = await client.get("/api/auth/me", headers=headers)
    assert me_resp.status_code == 200
    me = me_resp.json()
    assert me["diet"] == "jain"
    assert me["allergens"] == ["dairy", "peanuts"]
    assert me["city"] == "Bengaluru"
    assert me["default_budget"] == 500
    assert me["is_eval_user"] is True
    assert 12.8 <= me["lat"] <= 13.2
    assert 77.4 <= me["lng"] <= 77.8

    # Issuing a second token creates a distinct isolated user
    resp2 = await client.post("/api/eval/token", json=payload)
    assert resp2.status_code == 200
    me2 = (
        await client.get("/api/auth/me", headers={"Authorization": f"Bearer {resp2.json()['token']}"})
    ).json()
    assert me2["id"] != me["id"]


@pytest.mark.asyncio
async def test_eval_token_rejects_unknown_city(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Atlantis", "budget": 500},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "CITY_NOT_FOUND"


@pytest.mark.asyncio
async def test_signup_login_and_profile_update(client: AsyncClient) -> None:
    signup_resp = await client.post(
        "/api/auth/signup",
        json={
            "email": "foodie@example.com",
            "password": "StrongPassword123!",
            "name": "Aarav Mehta",
            "address": "Indiranagar 100ft Rd",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["tree_nuts"],
            "default_budget": 650,
        },
    )
    assert signup_resp.status_code == 201
    token = signup_resp.json()["token"]

    # Duplicate email rejected
    dup = await client.post(
        "/api/auth/signup",
        json={
            "email": "foodie@example.com",
            "password": "StrongPassword123!",
            "name": "Aarav Dup",
            "city": "Bengaluru",
        },
    )
    assert dup.status_code == 409

    # Login works with real bcrypt verification
    login_resp = await client.post(
        "/api/auth/login",
        json={"email": "foodie@example.com", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    headers = {"Authorization": f"Bearer {login_resp.json()['token']}"}

    # Wrong password rejected
    bad_login = await client.post(
        "/api/auth/login",
        json={"email": "foodie@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401

    # PATCH /api/auth/me updates persisted profile
    patch_resp = await client.patch(
        "/api/auth/me",
        headers=headers,
        json={"diet": "jain", "default_budget": 450, "allergens": ["peanuts", "soy"]},
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["diet"] == "jain"
    assert patched["default_budget"] == 450
    assert patched["allergens"] == ["peanuts", "soy"]

    # Invalid token rejected
    bad_me = await client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert bad_me.status_code == 401
    assert token != ""


async def test_official_city_and_profile_aliases(client, official_dataset_dir):
    from app.data_loader import load_restaurants
    from app.services.guardrails import find_allergen_conflicts

    cities = sorted({r.city for r in load_restaurants(official_dataset_dir / "restaurants.json")})
    for index, city in enumerate([*cities, "Bangalore"]):
        diet = ["jain", "eggetarian", "veg", "nonveg"][index % 4]
        response = await client.post(
            "/api/eval/token",
            json={
                "city": city.swapcase(),
                "diet": diet,
                "allergens": ["Peanut", "tree nuts", "tree_nut", "egg"],
            },
        )
        response.raise_for_status()
        user = (
            await client.get(
                "/api/auth/me", headers={"Authorization": "Bearer " + response.json()["token"]}
            )
        ).json()
        assert user["city"] == ("Bengaluru" if city == "Bangalore" else city)
        assert user["diet"] == diet and user["allergens"] == ["eggs", "peanuts", "tree_nuts"]
        assert (
            find_allergen_conflicts(user["allergens"], ["peanut", "tree nut", "EGG"])
            == user["allergens"]
        )
