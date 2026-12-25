from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # workspace root (TWIGGY/)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(BASE_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "Twiggy Genie"
    app_env: str = "development"
    debug: bool = False

    database_url: str = Field(
        default="postgresql+asyncpg://twiggy:twiggy@localhost:5432/twiggy",
        description="Async SQLAlchemy database URL (Neon/Supabase/local Postgres).",
    )
    auto_init_db: bool = True
    auto_seed_if_empty: bool = True

    jwt_secret_key: str = "dev-only-change-me-twiggy-genie-secret-key-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440

    cors_origins: str = "*"

    restaurants_data_path: str = "data/official/restaurants.json"
    dishes_data_path: str = "data/official/dishes.json"

    intents_data_path: str = "data/official/intents.json"

    llm_provider: Literal["groq", "gemini", "openrouter"] = "groq"
    llm_model: str = ""
    llm_input_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    llm_output_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    groq_api_key: str = ""
    groq_api_keys: str = Field(default="", repr=False)
    gemini_api_key: str = ""
    openrouter_api_key: str = ""
    deepgram_api_key: str = ""
    deepgram_keyterms: str = ""
    elevenlabs_api_key: str = Field(default="", repr=False)
    elevenlabs_voice_id: str = ""
    elevenlabs_model_id: str = "eleven_flash_v2_5"
    edge_tts_voice: Literal[
        "hi-IN-SwaraNeural", "hi-IN-MadhurNeural", "en-IN-NeerjaExpressiveNeural", "en-IN-PrabhatNeural"
    ] = "hi-IN-SwaraNeural"

    high_value_order_threshold_inr: int = Field(default=2000, gt=0, le=2000)
    confirmation_ttl_seconds: int = Field(default=300, gt=0, le=300)
    delivery_avg_speed_kmh: float = 25.0
    delivery_pickup_buffer_mins: int = 5
    gst_rate: float = 0.05
    base_delivery_fee_inr: int = 35
    free_delivery_threshold_inr: int = 499
    per_km_delivery_fee_inr: int = 6

    simulator_enabled: bool = True
    simulator_poll_interval_seconds: float = 2.0
    simulator_stage_interval_seconds: float = 15.0

    @model_validator(mode="after")
    def require_production_secret(self) -> "Settings":
        if self.app_env.strip().lower() in {"prod", "production"}:
            secret = self.jwt_secret_key.strip()
            if len(secret.encode("utf-8")) < 32 or secret.lower().startswith(("dev-only-", "replace")):
                raise ValueError("Set a private JWT_SECRET_KEY of at least 32 bytes in production.")
        return self

    def resolved_restaurants_path(self) -> Path:
        p = Path(self.restaurants_data_path)
        return p if p.is_absolute() else BASE_DIR / p

    def resolved_dishes_path(self) -> Path:
        p = Path(self.dishes_data_path)
        return p if p.is_absolute() else BASE_DIR / p

    def resolved_intents_path(self) -> Path:
        return BASE_DIR / self.intents_data_path

    def groq_api_key_list(self) -> list[str]:
        """Return deduplicated Groq API keys from GROQ_API_KEYS (falling back to GROQ_API_KEY)."""
        raw_items = [k.strip() for k in self.groq_api_keys.split(",") if k.strip()]
        if not raw_items and self.groq_api_key.strip():
            raw_items = [self.groq_api_key.strip()]
        seen: set[str] = set()
        result: list[str] = []
        for key in raw_items:
            if key not in seen:
                seen.add(key)
                result.append(key)
        return result

    def cors_origin_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
