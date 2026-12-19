"""Phase 1 tables (blueprint section 7). Later phases add item/crate/combat tables."""
from datetime import date, datetime, timezone

from sqlalchemy import (BigInteger, Date, DateTime, ForeignKey, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    coins: Mapped[int] = mapped_column(BigInteger, default=0)
    scrap: Mapped[int] = mapped_column(BigInteger, default=0)
    boss_shards: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    connections: Mapped[list["OAuthConnection"]] = relationship(back_populates="user")


class OAuthConnection(Base):
    __tablename__ = "oauth_connections"
    __table_args__ = (UniqueConstraint("user_id", "provider"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))  # "fitbit" | "mock"
    encrypted_access_token: Mapped[str | None] = mapped_column(Text)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[str] = mapped_column(String(255), default="")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="connections")


class StepLedger(Base):
    """One row per (user, provider, bucket). Re-syncs only apply the positive delta."""

    __tablename__ = "step_ledger"
    __table_args__ = (UniqueConstraint("user_id", "provider", "bucket_start", "bucket_end",
                                       name="uq_step_ledger_bucket"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    # Daily buckets: bucket_start = the provider-local calendar day, bucket_end = next day.
    bucket_start: Mapped[date] = mapped_column(Date)
    bucket_end: Mapped[date] = mapped_column(Date)
    raw_steps_total: Mapped[int] = mapped_column(Integer, default=0)  # highest total seen
    delta_steps_applied: Mapped[int] = mapped_column(Integer, default=0)  # cumulative applied
    coins_awarded: Mapped[int] = mapped_column(BigInteger, default=0)  # cumulative for bucket
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                onupdate=utcnow)
