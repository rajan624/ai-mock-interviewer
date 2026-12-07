from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from interviewer.db import Base


def now():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))


class Interview(Base):
    """A finished interview with its scorecard (live state lives in the session store)."""
    __tablename__ = "interviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    topics: Mapped[list] = mapped_column(JSON)
    level: Mapped[str] = mapped_column(String(20))
    overall: Mapped[float] = mapped_column(Float)
    scorecard: Mapped[dict] = mapped_column(JSON)
    transcript: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Resume(Base):
    """Resume text with emails/phones/links already removed."""
    __tablename__ = "resumes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    text: Mapped[str] = mapped_column(String(13000))
    source: Mapped[str] = mapped_column(String(10))  # pdf|link|text
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
