from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.normalization import allergen_key
from app.schemas.common import DietType


def _allergens(values: list[str]) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(x, str) for x in values):
        raise ValueError("Expected an array of allergen names.")
    return sorted({allergen_key(x) for x in values if x.strip()})


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=150)
    address: str = Field(default="", max_length=500)
    city: str = Field(min_length=1, max_length=100)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: DietType = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, ge=50, le=100000)

    @field_validator("password")
    @classmethod
    def bcrypt_input_length(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Use at most 72 UTF-8 bytes for the password.")
        return value

    @field_validator("allergens", mode="before")
    @classmethod
    def clean_allergens(cls, v: list[str] | None) -> list[str]:
        if v is None:
            return []
        return _allergens(v)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=150)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, min_length=1, max_length=100)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: DietType | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, ge=50, le=100000)

    @field_validator("allergens", mode="before")
    @classmethod
    def clean_allergens(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return _allergens(v)


class EvalTokenRequest(BaseModel):
    """Required automated test contract: POST /api/eval/token."""

    model_config = ConfigDict(extra="forbid")

    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=100)
    budget: int = Field(default=500, ge=1, le=100000)

    @field_validator("allergens", mode="before")
    @classmethod
    def clean_allergens(cls, v: list[str] | None) -> list[str]:
        if v is None:
            return []
        return _allergens(v)


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    address: str
    city: str
    lat: float
    lng: float
    diet: DietType
    allergens: list[str]
    default_budget: int
    is_eval_user: bool
    created_at: datetime
    updated_at: datetime


class AuthTokenResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserProfileResponse


class EvalTokenResponse(BaseModel):
    token: str
