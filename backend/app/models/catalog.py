from __future__ import annotations

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models._types import JSONB_TYPE


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    city: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    area: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    price_band: Mapped[int | None] = mapped_column(Integer)
    cuisines: Mapped[list[str]] = mapped_column(JSONB_TYPE, nullable=False, default=list)
    rating: Mapped[float] = mapped_column(Float, index=True, nullable=False, default=4.0)
    is_open: Mapped[bool] = mapped_column(Boolean, index=True, nullable=False, default=True)
    open_hours: Mapped[str] = mapped_column(String(100), nullable=False, default="09:00 - 23:00")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    dishes: Mapped[list[Dish]] = relationship(
        "Dish", back_populates="restaurant", cascade="all, delete-orphan"
    )


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (
        Index("ix_dishes_restaurant_diet_price", "restaurant_id", "diet_type", "price_inr"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("restaurants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cuisine: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    diet_type: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    is_jain_friendly: Mapped[bool] = mapped_column(Boolean, index=True, nullable=False, default=False)
    spice_score: Mapped[int | None] = mapped_column(Integer)
    spice_level: Mapped[str] = mapped_column(String(20), index=True, nullable=False, default="medium")
    allergens: Mapped[list[str]] = mapped_column(JSONB_TYPE, nullable=False, default=list)
    price_inr: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    prep_time_mins: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    rating: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)
    is_available: Mapped[bool] = mapped_column(Boolean, index=True, nullable=False, default=True)

    restaurant: Mapped[Restaurant] = relationship("Restaurant", back_populates="dishes")
