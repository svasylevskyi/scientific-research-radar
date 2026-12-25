"""Collect first occurrences in the product transaction. No network I/O here."""
import logging
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Iterator
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.analytics import AccountMilestone, AnalyticsEvent, AnalyticsGrant
from app.models.billing_invoice import BillingInvoice
from app.models.digest_run import DigestRun, DigestRunStatus
from app.models.stripe_sandbox import SandboxCheckout
from app.models.subscription_plan import SubscriptionPlanRevision
from app.models.user import User
from app.services import analytics_consent as consent
from app.services.research_quality_service import delivery_allowed

PLANS = {"explorer": "Explorer", "researcher": "Researcher", "professional": "Professional"}
INTERVALS = {"monthly": "monthly", "annual": "yearly"}


@contextmanager
def optional(db: Session) -> Iterator[None]:
    # Flush product changes outside the savepoint so actual product errors propagate.
    db.flush()
    try:
        with db.begin_nested():
            yield
    except Exception:
        logging.getLogger(__name__).warning("Optional analytics capture skipped")


def first(db: Session, user_id: UUID, name: str, at: datetime, settings: Settings) -> AnalyticsGrant | None:
    # Remember only that this already happened, even when collection is disabled.
    # No time, client, digest, invoice or consent details for an unlinked account.
    user = db.get(User, user_id)
    if not user or not consent.eligible(user):
        return None
    won = db.scalar(insert(AccountMilestone).values(user_id=user_id, name=name)
                    .on_conflict_do_nothing().returning(AccountMilestone.name))
    return consent.current(db, user_id, at) if won and consent.enabled(settings) else None


def digest_created(db: Session, user_id: UUID) -> None:
    with optional(db):
        now = datetime.now(UTC)
        grant = first(db, user_id, "first_digest_created", now, get_settings())
        if grant and consent.matches_browser(db, grant):
            session = grant.session_id
            if session and not 0 <= now.timestamp() - session < timedelta(minutes=30).total_seconds():
                session = None
            db.add(AnalyticsEvent(grant_id=grant.id, name="first_digest_created", occurred_at=now,
                                  session_id=session))


def digest_completed(db: Session, run: DigestRun) -> None:
    with optional(db):
        if (run.status != DigestRunStatus.COMPLETED or not run.completed_at
                or run.quality_status == "hold" or not delivery_allowed(run)
                or not run.briefing or not run.briefing.executive_summary.strip()
                or not run.briefing.content_markdown.strip()):
            return
        grant = first(db, run.owner_id, "first_digest_completed", run.completed_at, get_settings())
        if grant and run.trigger in {"manual", "scheduled"}:
            db.add(AnalyticsEvent(grant_id=grant.id, name="first_digest_completed",
                                  occurred_at=run.completed_at, run_trigger=str(run.trigger)))


def checkout_started(db: Session, checkout: SandboxCheckout, settings: Settings) -> None:
    if checkout.livemode and consent.enabled(settings):
        with optional(db):
            grant = consent.current(db, checkout.user_id, datetime.now(UTC))
            if grant and consent.matches_browser(db, grant):
                grant.checkout_id = checkout.id


def paid_subscription(db: Session, checkout: SandboxCheckout, assessment: dict, settings: Settings) -> None:
    if (not checkout.livemode or not settings.stripe_livemode or not checkout.latest_invoice_id
            or not checkout.price_matches or checkout.subscription_status != "active"
            or assessment["status"] != "paid" or not assessment["covered"] or assessment["issue"]):
        return
    with optional(db):
        invoice = db.get(BillingInvoice, checkout.latest_invoice_id)
        if (not invoice or invoice.checkout_id != checkout.id or invoice.issue
                or invoice.status != "paid" or invoice.amount_remaining or invoice.amount_paid <= 0
                or invoice.amount_due != invoice.amount_paid or not invoice.paid_at):
            return
        grant = first(db, checkout.user_id, "purchase", invoice.paid_at, settings)
        if (not grant or grant.checkout_id != checkout.id or invoice.billing_reason != "subscription_create"
                or invoice.currency != "eur" or checkout.interval not in INTERVALS):
            return
        plan = db.get(SubscriptionPlanRevision, checkout.plan_revision_id)
        if plan and plan.code in PLANS:
            db.add(AnalyticsEvent(grant_id=grant.id, name="purchase", occurred_at=invoice.paid_at,
                                  source_id=invoice.id, tier=plan.code, interval=INTERVALS[checkout.interval],
                                  gross_minor=invoice.amount_paid))
