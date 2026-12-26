from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class GroupCart(Base):
    """Short-lived shared draft. The host's commerce cart stays separate until handoff."""
    __tablename__ = "group_carts"

    code: Mapped[str] = mapped_column(String(48), primary_key=True)
    host: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    restaurant: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="CASCADE"))
    budget: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="open")
    members: Mapped[dict] = mapped_column(JSON)
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
