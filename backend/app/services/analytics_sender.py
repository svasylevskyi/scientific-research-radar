"""One opt-in Measurement Protocol sender. Never log the URL, payload or exceptions."""
import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http.client import HTTPSConnection
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.analytics import AnalyticsEvent, AnalyticsGrant
from app.services import analytics_consent as consent
from app.services.analytics_billing import verify_sale
from app.services.analytics_events import INTERVALS, PLANS
from app.services.billing_provider import StripeSandboxClient

MEASUREMENT = "G-GT60BYE3TB"
logger = logging.getLogger(__name__)


def ready(settings: Settings) -> bool:
    return consent.enabled(settings) and bool(settings.ga4_api_secret and settings.ga4_api_secret.get_secret_value().strip())


def payload(event: AnalyticsEvent, grant: AnalyticsGrant) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if event.name == "first_digest_created":
        if (event.session_id and 0 <= event.occurred_at.timestamp() - event.session_id < 1800
                and datetime.now(UTC).timestamp() - event.session_id < 86400):
            params["session_id"] = event.session_id
    elif event.name == "first_digest_completed" and event.run_trigger in {"manual", "scheduled"}:
        params["run_trigger"] = event.run_trigger
    elif event.name in {"purchase", "refund"}:
        tier, interval = event.tier, event.interval
        if (tier not in PLANS or interval not in INTERVALS.values() or not event.gross_minor
                or event.tax_minor is None or not 0 <= event.tax_minor <= event.gross_minor):
            raise ValueError("Invalid sale details")
        purchase = event.name == "purchase"
        transaction = event.id if purchase else event.purchase_id
        if not transaction:
            raise ValueError("Missing sale")
        amount = (event.gross_minor - event.tax_minor) / 100
        params.update(transaction_id=str(transaction), currency="EUR", value=amount, tax=event.tax_minor / 100,
                      items=[dict(item_id=f"{tier}_{interval}", item_name=PLANS[tier], price=amount, quantity=1)])
        if purchase:
            params.update(plan_tier=tier, billing_interval=interval)
    else:
        raise ValueError("Invalid analytics event")
    return {"client_id": grant.client_id, "timestamp_micros": int(event.occurred_at.timestamp() * 1_000_000),
            "consent": {"ad_user_data": "DENIED", "ad_personalization": "DENIED"},
            "events": [{"name": event.name, "params": params}]}


class NotConnected(Exception):
    """No request bytes were sent."""


def post(settings: Settings, body: dict) -> int:
    if not ready(settings) or not settings.ga4_api_secret:
        raise RuntimeError("GA4 disabled")
    # http.client does not follow redirects or log the secret-bearing request URL.
    query = urlencode({"measurement_id": MEASUREMENT, "api_secret": settings.ga4_api_secret.get_secret_value()})
    connection = HTTPSConnection("www.google-analytics.com", timeout=4)
    try:
        try:
            connection.connect()
        except OSError:
            raise NotConnected from None
        connection.request("POST", "/mp/collect?" + query, json.dumps(body, allow_nan=False).encode(),
                           {"Content-Type": "application/json"})
        return connection.getresponse().status
    finally:
        connection.close()


def active(db: Session, event: AnalyticsEvent) -> AnalyticsGrant | None:
    now = datetime.now(UTC)
    grant = db.get(AnalyticsGrant, event.grant_id)
    if (grant and now - timedelta(hours=72) < event.occurred_at <= now
            and consent.current(db, grant.user_id, event.occurred_at) == grant):
        return grant
    return None


def retry(event: AnalyticsEvent) -> None:
    if event.attempts >= 4:
        event.status = "failed"
    else:
        event.status = "pending"
        event.next_attempt_at = datetime.now(UTC) + timedelta(seconds=30 * 4 ** (event.attempts - 1))


def dispatch(db: Session, settings: Settings, *, send: Callable[[Settings, dict], int] = post,
             stripe: StripeSandboxClient | None = None) -> bool:
    if not ready(settings):
        return False
    event = db.scalar(select(AnalyticsEvent).where(AnalyticsEvent.status == "pending",
                      or_(AnalyticsEvent.next_attempt_at.is_(None), AnalyticsEvent.next_attempt_at <= datetime.now(UTC)))
                      .order_by(AnalyticsEvent.occurred_at).limit(1).with_for_update(skip_locked=True))
    if not event:
        return False
    event.attempts += 1
    if not active(db, event) or (event.name in {"purchase", "refund"} and not settings.stripe_livemode):
        event.status = "skipped"
    elif event.name == "purchase":
        try:
            if not verify_sale(db, event, stripe or StripeSandboxClient(settings)):
                event.status = "skipped"
        except Exception:
            # Only a read from Stripe was attempted. It is safe to retry.
            retry(event)
            db.commit()
            return True
    if event.status == "skipped":
        db.commit()
        return True

    # Commit the claim BEFORE transmission. MP has no general idempotency key.
    # A worker crash or lost response must never produce an automatic duplicate.
    key = event.id
    event.status = "uncertain"
    db.commit()
    db.expire_all()
    claimed = db.get(AnalyticsEvent, key)
    if not claimed:
        return True  # Withdrawal cascaded while preparing the event.
    grant = active(db, claimed)
    if not grant or not ready(settings):
        claimed.status = "skipped"
    else:
        try:
            code = send(settings, payload(claimed, grant))
        except NotConnected:
            retry(claimed)
        except Exception:
            logger.warning("Analytics delivery outcome unknown")
        else:
            if 200 <= code < 300:
                claimed.status = "sent"
                claimed.sent_at = datetime.now(UTC)
            else:
                claimed.status = "failed"
    db.commit()
    return True


def cleanup(db: Session) -> None:
    db.execute(delete(AnalyticsGrant).where(AnalyticsGrant.expires_at <= datetime.now(UTC)))
    db.commit()


async def worker_loop(factory: Callable[[], Session], settings: Settings) -> None:
    def one() -> bool:
        with factory() as db:
            return dispatch(db, settings)

    while True:
        try:
            if await asyncio.to_thread(one):
                continue
        except Exception:
            logger.warning("Analytics worker tick failed")
        await asyncio.sleep(5)
