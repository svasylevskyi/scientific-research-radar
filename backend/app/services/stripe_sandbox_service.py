"""Checkout commands and canonical billing reconciliation.

Account-row writes serialize checkout creation and provider observations on
PostgreSQL. An attempt and its exact parameters are committed BEFORE Stripe
is called so that ambiguous failures can only resume the same idempotent request.
"""

import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, update
from app.services.analytics_events import checkout_started, paid_subscription
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.stripe_sandbox import (
    SandboxBillingAccount,
    SandboxCheckout,
    SandboxStripeEvent,
)
from app.models.subscription_plan import SubscriptionPlanRevision
from app.services.billing_change_observation import observe as observe_change
from app.services.billing_change_observation import paid
from app.services.billing_invoice_service import (
    INVOICE_EVENTS,
    assessment,
    observe,
    reconcile,
    retrieve,
    subscription_id,
)
from app.services.billing_notification_service import capture
from app.services.billing_policy import available, require_opt_in
from app.services.billing_policy import blocking_change as blocking
from app.services.billing_policy import blocking_upgrade as upgrade_pending
from app.services.billing_provider import (
    STATUSES,
    TERMINAL,
    StripeSandboxClient,
    enabled,
    identifier,
    redirect_url,
    tagged,
    utc,
)
from app.services.billing_upgrade_observation import observe as observe_upgrade
from app.services.stripe_catalogue_service import StripeCatalogueError
from app.services.subscription_access_service import resolve

from app.services.stripe_environment import ensure_database_mode, matches_metadata

Error = StripeCatalogueError
EVENTS = {"checkout.session.completed", "checkout.session.expired", "customer.subscription.created",
          "customer.subscription.updated", "customer.subscription.deleted",
          "customer.subscription.pending_update_applied", "customer.subscription.pending_update_expired"} | INVOICE_EVENTS


def lock_account(db, user_id, *, allow_closing=False):
    insert = pg_insert
    db.execute(insert(SandboxBillingAccount).values(user_id=user_id, lock_version=0).on_conflict_do_nothing())
    db.execute(update(SandboxBillingAccount).where(SandboxBillingAccount.user_id == user_id)
               .values(lock_version=SandboxBillingAccount.lock_version + 1))
    if not allow_closing:
        from app.models.user import User
        if db.scalar(select(User.closure_requested_at).where(User.id == user_id)) is not None:
            raise Error("This account is closing. Billing changes are unavailable.", 409)


def latest(db, user_id):
    return db.scalar(select(SandboxCheckout).where(SandboxCheckout.user_id == user_id)
        .order_by(SandboxCheckout.created_at.desc(), SandboxCheckout.id.desc()).limit(1)
        .execution_options(populate_existing=True))


def explorer(db):
    return db.scalar(select(SubscriptionPlanRevision).where(SubscriptionPlanRevision.code == "explorer")
        .order_by(SubscriptionPlanRevision.revision.desc()).limit(1))


def serialized(row):
    return {key: utc(value) if isinstance(value := getattr(row, key), datetime) else value for key in (
        "id", "plan_revision_id", "interval", "checkout_status", "subscription_status",
        "cancel_at_period_end", "price_matches", "period_end", "observed_at", "created_at")}


def overview(db, settings, user_id):
    plan = explorer(db)
    rows = list(db.scalars(select(SandboxCheckout).where(SandboxCheckout.user_id == user_id)
        .order_by(SandboxCheckout.created_at.desc(), SandboxCheckout.id.desc()).limit(20)))
    return {"mode": settings.stripe_mode, "enabled": settings.effective_stripe_checkout_enabled,
        "plan": {"revision": plan.revision, "configuration": plan.configuration} if plan else None,
        "attempts": [{**serialized(row), "revision": db.get(SubscriptionPlanRevision, row.plan_revision_id).revision} for row in rows],
        "portal_available": bool(rows and rows[0].customer_id and settings.effective_stripe_portal_configuration_id)}


def observe_subscription(db, client, row, subscription_id):
    # Materialize an elapsed fallback before recovery can replace the old observation.
    resolve(db, row.user_id, client.settings if hasattr(client, 'settings') else None)
    subscription_id = identifier(subscription_id, "sub_")
    value = client.request("GET", f"subscriptions/{subscription_id}")
    tagged(value, row)
    if value.get("id") != subscription_id or value.get("object") != "subscription":
        raise Error("Stripe returned an unexpected subscription.")
    customer = identifier(value.get("customer"), "cus_")
    if (row.subscription_id and row.subscription_id != subscription_id) or (row.customer_id and row.customer_id != customer):
        raise Error("Stripe subscription ownership changed unexpectedly.")
    status = value.get("status")
    if status not in STATUSES:
        raise Error("Stripe returned an unknown subscription status.")
    observe_change(db, client=client, checkout=row, value=value)
    observe_upgrade(db, client=client, checkout=row, value=value)
    items = (value.get("items") or {}).get("data") or []
    row.price_matches = (len(items) == 1 and (items[0].get("price") or {}).get("id") == row.price_id
                         and items[0].get("quantity") == 1)
    end = items[0].get("current_period_end", value.get("current_period_end")) if items else value.get("current_period_end")
    try:
        row.period_end = datetime.fromtimestamp(end, timezone.utc) if end is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        raise Error("Stripe returned an unexpected subscription period.") from None
    stamp = datetime.now(timezone.utc)
    start = items[0].get("current_period_start", value.get("current_period_start")) if items else value.get("current_period_start")
    try:
        row.period_start = datetime.fromtimestamp(start, timezone.utc) if start is not None else None
        anchor = value.get("billing_cycle_anchor")
        row.billing_anchor = datetime.fromtimestamp(anchor, timezone.utc) if anchor is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        raise Error("Stripe returned an unexpected subscription anchor.") from None
    if status == "active" and row.price_matches:
        row.active_through = row.period_end
        row.delinquent_since = None
    elif status == "past_due" and row.delinquent_since is None:
        # Stable across reconciliation; delayed events cannot restart the grace clock.
        row.delinquent_since = min(stamp, utc(row.period_start)) if row.period_start else stamp
    row.subscription_id, row.customer_id, row.subscription_status = subscription_id, customer, status
    row.cancel_at_period_end = value.get("cancel_at_period_end") is True
    reconcile(db, client, row, value.get('latest_invoice'))
    row.observed_at = datetime.now(timezone.utc)
    from app.core.config import get_settings
    settings = client.settings if hasattr(client, 'settings') else get_settings()
    paid(db, checkout=row, settings=settings)
    coverage = assessment(db, row, datetime.now(timezone.utc), settings.subscription_grace_days)
    capture(db, row, coverage)
    paid_subscription(db, row, coverage, settings)
    db.flush()
    resolve(db, row.user_id, client.settings if hasattr(client, "settings") else None)


def observe_checkout(db, client, row, value):
    tagged(value, row)
    session_id = identifier(value.get("id"), "cs_live_" if row.livemode else "cs_test_")
    if (row.checkout_id and row.checkout_id != session_id) or value.get("mode") != "subscription" or value.get("client_reference_id") != str(row.id):
        raise Error("Stripe returned an unexpected checkout.")
    if value.get("status") not in {"open", "complete", "expired"}:
        raise Error("Stripe returned an unknown checkout status.")
    row.checkout_id, row.checkout_status = session_id, value["status"]
    if value.get("subscription"):
        observe_subscription(db, client, row, value["subscription"])
        if value.get("customer") != row.customer_id:
            raise Error("Stripe checkout customer does not match its subscription.")
    elif value["status"] == "complete":
        raise Error("The completed checkout has no subscription yet. Refresh shortly.", 503)
    row.observed_at = datetime.now(timezone.utc)


def sync_attempt(db, client, row):
    if hasattr(client, "settings") and row.livemode != client.settings.stripe_livemode:
        raise Error("Saved checkout belongs to a different Stripe mode.", 409)
    if row.checkout_id:
        value = client.request("GET", f"checkout/sessions/{identifier(row.checkout_id, 'cs_live_' if row.livemode else 'cs_test_')}")
        observe_checkout(db, client, row, value)
        # A subscription event can arrive before checkout completion.
        if row.subscription_id and not value.get("subscription"):
            observe_subscription(db, client, row, row.subscription_id)
        return value
    if row.subscription_id:
        observe_subscription(db, client, row, row.subscription_id)
    return None


def checkout_plan(db, client, code, revision, interval, *, subscriber=True):
    """Validate the reviewed target before invalidating any existing checkout."""
    if interval not in {"monthly", "annual"}:
        raise Error("Choose Monthly or Yearly billing.", 422)
    plan = db.scalar(select(SubscriptionPlanRevision).where(SubscriptionPlanRevision.code == code).order_by(SubscriptionPlanRevision.revision.desc()).limit(1))
    if not plan or plan.revision != revision:
        raise Error("The plan changed. Reload and review its latest revision.", 409)
    if subscriber:
        if not available(plan):
            raise Error("This plan is not available for subscriber checkout. Review the current plans.", 409)
    if plan.configuration.get("billing_type") == "free":
        raise Error("The Free tier is managed in Radar and does not use Stripe Checkout.", 422)
    if plan.configuration["state"] == "archived":
        raise Error("Archived plans cannot be tested.", 422)
    # Trial/quota settings remain catalogue-only in this initial paid test.
    if plan.configuration.get("trial_days", 0):
        raise Error("Checkout requires a plan revision with no trial.", 422)
    price_key = "monthly_price" if interval == "monthly" else "annual_price"
    mapping_key = "monthly_price_id" if interval == "monthly" else "annual_price_id"
    price = (plan.configuration.get("stripe_sandbox") or {}).get(mapping_key)
    if plan.configuration.get(price_key) is None or not price:
        raise Error("This interval has no mapped price.", 422)
    report = client.mapping(plan.configuration)
    if not report["matches"]:
        raise Error("The saved plan revision no longer matches Stripe: " + "; ".join(report["issues"]), 422)
    return plan, price


def billing_return_url(settings, subscriber):
    if subscriber:
        return settings.workspace_base_url + "/radar/subscription"
    return settings.admin_base_url + "/admin/subscription-testing"


def replacement_pending(row):
    return bool(row and (row.replacement_intent or {}).get("state") == "pending")


def _checkout_quote(value, code, interval, expected_minor):
    """Only describe an unambiguous single-item, tax-inclusive EUR quote."""
    details = value.get("total_details")
    if not isinstance(details, dict) or value.get("currency") != "eur":
        return None
    total, subtotal = value.get("amount_total"), value.get("amount_subtotal")
    tax, discount, shipping = (details.get("amount_" + k) for k in ("tax", "discount", "shipping"))
    if "amount_shipping" in details and shipping is None and not value.get("shipping_cost"):
        shipping = 0  # Stripe returns null when shipping is not applicable.
    if (any(type(n) is not int or n < 0 for n in (total, subtotal, tax, discount, shipping))
            or shipping or subtotal != expected_minor or total != subtotal - discount or total <= tax):
        return None
    return {"code": code, "interval": interval, "currency": "EUR",
            "net_amount_minor": total - tax, "sandbox": not value["livemode"]}


def start_checkout(db, settings, user_id, revision, interval, *, client=None, code="explorer", subscriber=False,
                   expected_attempt_id=None, replacement_source_id=None):
    ensure_database_mode(db, settings)
    enabled(settings)
    client = client or StripeSandboxClient(settings)
    lock_account(db, user_id)
    if upgrade_pending(db, user_id=user_id) or blocking(db, user_id=user_id):
        raise Error('Resolve the pending subscription change before starting another checkout.', 409)
    if subscriber:
        require_opt_in(db, user_id=user_id)
    row = latest(db, user_id)
    if expected_attempt_id is not None and (not row or row.id != expected_attempt_id):
        raise Error("Checkout changed in another window. Refresh and review it.", 409)
    replacement_source = None
    if replacement_source_id is not None:
        intent = (row.replacement_intent or {}) if row else {}
        if (not row or row.id != replacement_source_id or row.checkout_status != "expired"
            or row.subscription_id or intent.get("state") != "pending"
            or (intent.get("code"), intent.get("revision"), intent.get("interval")) != (code, revision, interval)):
            raise Error("The checkout replacement is no longer available. Refresh billing.", 409)
        replacement_source = row
    elif replacement_pending(row):
        raise Error("Checkout replacement is being verified. Resume the saved replacement first.", 409)
    if row:
        value = sync_attempt(db, client, row)
        if row.subscription_id and row.subscription_status not in TERMINAL:
            db.commit()  # Preserve this verified observation even when creation is blocked.
            raise Error("You already have a subscription. Manage it in the billing portal before starting another.", 409)
        if row.checkout_status in {"creating", "open"}:
            saved_plan = db.get(SubscriptionPlanRevision, row.plan_revision_id)
            if saved_plan.code != code or saved_plan.revision != revision or row.interval != interval:
                db.commit()
                raise Error("An earlier checkout is pending. Resume its original plan revision and interval, or wait for its expiry and refresh.", 409)
            if value and row.checkout_status == "open":
                url = redirect_url(value.get("url"), "checkout.stripe.com")
                db.commit()
                return {"url": url}
            # The provider may prune idempotency keys after 24 hours. Never create
            # a second session when an old attempt's original result is unknown.
            if (datetime.now(timezone.utc) - utc(row.created_at)).total_seconds() > 23 * 3600:
                db.commit()
                raise Error("This unresolved checkout is too old to retry safely. An operator must reconcile it in Stripe before another checkout can start.", 409)
        else:
            if expected_attempt_id is not None and replacement_source is None:
                db.commit()
                raise Error("The saved checkout has finished. Refresh before choosing again.", 409)
            row = None
    # Only the request allocating a new attempt can describe it as new. Retries,
    # concurrent handoffs and resumed sessions still return just the redirect.
    expected_minor = None
    if row is None:
        plan, price = checkout_plan(db, client, code, revision, interval, subscriber=subscriber)
        if subscriber and plan.configuration["currency"].upper() == "EUR":
            price_key = "monthly_price" if interval == "monthly" else "annual_price"
            expected_minor = int(Decimal(plan.configuration[price_key]) * 100)
        attempt_id = uuid4()
        base = billing_return_url(settings, subscriber)
        params = {"mode": "subscription", "payment_method_types[0]": "card",
            "line_items[0][price]": price, "line_items[0][quantity]": "1",
            "client_reference_id": str(attempt_id), "metadata[radar_attempt_id]": str(attempt_id),
            "metadata[radar_sandbox]": "1", "subscription_data[metadata][radar_attempt_id]": str(attempt_id),
            "subscription_data[metadata][radar_sandbox]": "1", "automatic_tax[enabled]": "false",
            "success_url": base + "?stripe_return=checkout", "cancel_url": base + "?stripe_return=cancel",
            "expires_at": str(int(time.time()) + 3600)}
        params["metadata[radar_mode]"] = settings.stripe_mode
        params["subscription_data[metadata][radar_mode]"] = settings.stripe_mode
        if settings.stripe_livemode:
            del params["metadata[radar_sandbox]"]
            del params["subscription_data[metadata][radar_sandbox]"]
        row = SandboxCheckout(id=attempt_id, user_id=user_id, plan_revision_id=plan.id,
                              interval=interval, price_id=price, parameters=params)
        db.add(row)
        if subscriber:
            checkout_started(db, row, settings)
        if replacement_source is not None:
            replacement_source.replacement_intent = {
                **replacement_source.replacement_intent,
                "state": "replaced", "successor_id": str(attempt_id),
            }
        db.commit()  # Both successor intent and predecessor linkage survive a timeout.
        lock_account(db, user_id)
        db.refresh(row)
        current = latest(db, user_id)
        if not current or current.id != row.id or replacement_pending(current):
            raise Error("Checkout changed in another window. Refresh and review it.", 409)
        if row.subscription_id and row.subscription_status not in TERMINAL:
            db.commit()
            raise Error("You already have a subscription. Review billing before choosing another.", 409)
        if row.checkout_id:  # A concurrent retry/webhook already received it.
            value = sync_attempt(db, client, row)
            db.commit()
            if row.checkout_status != "open":
                raise Error("Checkout has finished. Refresh its saved status.", 409)
            return {"url": redirect_url(value.get("url"), "checkout.stripe.com")}
    value = client.request("POST", "checkout/sessions", data=row.parameters,
                           idempotency_key=f"radar-sandbox-checkout-{row.id}")
    observe_checkout(db, client, row, value)
    db.commit()
    if row.checkout_status != "open":
        raise Error("Checkout has finished. Refresh its saved status.", 409)
    url = redirect_url(value.get("url"), "checkout.stripe.com")
    if expected_minor is not None:
        quote = _checkout_quote(value, code, interval, expected_minor)
        if quote:
            return {"url": url, "new_checkout": quote}
    return {"url": url}


def refresh(db, settings, user_id, *, client=None):
    client = client or StripeSandboxClient(settings)
    lock_account(db, user_id)
    row = latest(db, user_id)
    if row:
        sync_attempt(db, client, row)
    db.commit()
    return overview(db, settings, user_id)


def portal(db, settings, user_id, *, client=None, subscriber=False, cancel=False):
    ensure_database_mode(db, settings)
    enabled(settings)
    client = client or StripeSandboxClient(settings)
    config_id = settings.effective_stripe_portal_configuration_id
    if not config_id:
        raise Error("Configure a Stripe customer portal first. See the setup guide.", 503)
    config_id = identifier(config_id, "bpc_")
    lock_account(db, user_id)
    row = latest(db, user_id)
    if not row or not row.customer_id:
        raise Error("Complete a checkout before opening the portal.", 409)
    change_pending = blocking(db, user_id=user_id) is not None or upgrade_pending(db, user_id=user_id) is not None
    if change_pending and cancel:
        raise Error("Resolve the pending subscription change before cancelling renewal.", 409)
    config = client.request("GET", f"billing_portal/configurations/{config_id}")
    features = config.get("features") or {}
    if (config.get("id") != config_id or config.get("active") is not True
        or (features.get("subscription_update") or {}).get("enabled") is not False
        or (features.get("subscription_cancel") or {}).get("enabled") is not True
        or (features.get("subscription_cancel") or {}).get("mode") != "at_period_end"):
        raise Error("The Stripe portal must be active, allow cancellation at period end, and disable subscription plan updates.", 422)
    data = {"customer": row.customer_id, "configuration": config_id,
        "return_url": billing_return_url(settings, subscriber) + "?stripe_return=portal"}
    if change_pending:
        data["flow_data[type]"] = "payment_method_update"
    if cancel:
        if not row.subscription_id or row.subscription_status in TERMINAL or row.cancel_at_period_end:
            raise Error("No renewable subscription is available to cancel. Refresh billing status.", 409)
        data.update({"flow_data[type]": "subscription_cancel",
            "flow_data[subscription_cancel][subscription]": identifier(row.subscription_id, "sub_")})
    value = client.request("POST", "billing_portal/sessions", data=data)
    if value.get("object") != "billing_portal.session" or value.get("customer") != row.customer_id:
        raise Error("Stripe returned an unexpected portal customer.")
    url = redirect_url(value.get("url"), "billing.stripe.com")
    db.commit()
    return {"url": url}


def verify_event(body, signature, settings, *, now=None):
    secret = settings.effective_stripe_webhook_secret
    if not secret or not secret.get_secret_value().startswith("whsec_"):
        raise Error("Stripe webhook is not configured.", 503)
    try:
        parts = [item.split("=", 1) for item in signature.split(",")]
        timestamps = [value for key, value in parts if key == "t"]
        if len(timestamps) != 1 or abs((time.time() if now is None else now) - int(timestamps[0])) > 300:
            raise ValueError()
        digest = hmac.new(secret.get_secret_value().encode(), timestamps[0].encode() + b"." + body, hashlib.sha256).hexdigest()
        if not any(hmac.compare_digest(digest, value) for key, value in parts if key == "v1"):
            raise ValueError()
        event = json.loads(body)
        if (not isinstance(event, dict) or event.get("livemode") is not settings.stripe_livemode
            or event.get("object") != "event" or not isinstance(event.get("type"), str)):
            raise ValueError()
        identifier(event.get("id"), "evt_")
        return event
    except (ValueError, TypeError, Error):
        raise Error("Invalid Stripe webhook signature or payload.", 400) from None


def handle_event(db, settings, event, *, client=None, commit=True):
    if event["type"] not in EVENTS:
        return {"received": True}
    obj = (event.get("data") or {}).get("object")
    if not isinstance(obj, dict):
        raise Error("Invalid sandbox event object.", 400)
    metadata = obj.get("metadata") or {}
    if not matches_metadata(metadata, settings.stripe_mode):
        return {"received": True}
    try:
        attempt_id = UUID(metadata.get("radar_attempt_id", ""))
    except (ValueError, TypeError, AttributeError):
        raise Error("Invalid sandbox attempt identifier.", 400) from None
    row = db.get(SandboxCheckout, attempt_id)
    if not row:
        return {"received": True}
    if row.livemode != settings.stripe_livemode:
        raise Error("Saved checkout belongs to a different Stripe mode.", 409)
    lock_account(db, row.user_id)
    db.refresh(row)
    if db.get(SandboxStripeEvent, event["id"]):
        if commit:
            db.commit()
        return {"received": True}
    client = client or StripeSandboxClient(settings)
    # Fetch canonical state while holding the account lock. Out-of-order event
    # snapshots can never regress status or the current billing period.
    if event['type'] in INVOICE_EVENTS:
        invoice = retrieve(client, obj.get('id'))
        observe_subscription(db, client, row, subscription_id(invoice))
        observe(db, row, retrieve(client, invoice["id"]))
    elif event["type"].startswith("customer.subscription."):
        observe_subscription(db, client, row, obj.get("id"))
    else:
        session_id = identifier(obj.get("id"), "cs_live_" if row.livemode else "cs_test_")
        value = client.request("GET", f"checkout/sessions/{session_id}")
        observe_checkout(db, client, row, value)
    db.add(SandboxStripeEvent(id=event["id"], checkout_id=row.id, event_type=event["type"]))
    if commit:
        db.commit()
    return {"received": True}
