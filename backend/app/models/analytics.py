"""Account facts are independent of short-lived, revocable analytics data."""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AccountMilestone(Base):
    __tablename__ = "account_milestones"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(32), primary_key=True)


class AnalyticsGrant(Base):
    __tablename__ = "analytics_grants"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    version: Mapped[str] = mapped_column(String(8))
    choice_ms: Mapped[int] = mapped_column(BigInteger)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    client_id: Mapped[str] = mapped_column(String(32))
    session_id: Mapped[int | None] = mapped_column(BigInteger)
    checkout_id: Mapped[UUID | None]


class AnalyticsEvent(Base):
    """Only allowlisted facts. Neither provider payloads nor pre-built hits are stored."""
    __tablename__ = "analytics_events"
    __table_args__ = (Index("ix_analytics_ready", "status", "occurred_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    grant_id: Mapped[UUID] = mapped_column(ForeignKey("analytics_grants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    session_id: Mapped[int | None] = mapped_column(BigInteger)
    run_trigger: Mapped[str | None] = mapped_column(String(12))
    # Stripe references are private. Only the random event UUID of a sale goes to GA.
    source_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    payment_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    purchase_id: Mapped[UUID | None] = mapped_column(index=True)
    tier: Mapped[str | None] = mapped_column(String(24))
    interval: Mapped[str | None] = mapped_column(String(8))
    gross_minor: Mapped[int | None]
    tax_minor: Mapped[int | None]
