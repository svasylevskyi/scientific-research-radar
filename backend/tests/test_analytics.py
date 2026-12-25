"""Only synthetic accounts and in-memory transports. Never call Google or Stripe."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from starlette.requests import Request

from app.core.config import Settings, get_settings
from app.main import app
from app.models.analytics import AccountMilestone, AnalyticsEvent, AnalyticsGrant
from app.models.subscription_access import SubscriptionAccessPolicy
from app.models.stripe_sandbox import SandboxCheckout
from app.models.subscription_plan import SubscriptionPlanRevision
from app.models.user import User
from app.services import analytics_consent as consent, analytics_events as events, analytics_sender as sender
from app.services import stripe_sandbox_service as billing
from test_billing_invoices import invoice
from test_digests import _authorization, _digest_payload, _register
from test_stripe_catalogue import configuration
from test_stripe_live import LiveProvider
from test_stripe_sandbox import signed

PUBLIC = "https://getresearchradar.com"
WORKSPACE = "https://workspace.getresearchradar.com"
CLIENT = "987654.1750100000"
LINK = "/api/v1/analytics/link"
WITHDRAW = "/api/v1/analytics/withdraw"


@pytest.fixture
def configured(client, monkeypatch):
    settings = Settings(radar_host_mode="split", frontend_base_url=PUBLIC, refresh_cookie_secure=True,
                        stripe_webhook_secret="whsec_testing").model_copy(update={
        "ga4_server_enabled": True, "environment": "production", "stripe_mode": "live",
        "ga4_api_secret": SecretStr("fake-test-only"), "stripe_checkout_enabled": True,
        "stripe_api_key": SecretStr("rk_live_fake"),
    })
    app.dependency_overrides[get_settings] = lambda: settings
    monkeypatch.setattr(events, "get_settings", lambda: settings)
    client.base_url = WORKSPACE
    client.headers["origin"] = WORKSPACE
    return settings


@pytest.fixture
def account(client, configured):
    registration = _register(client, "reader@example.com", "Example Reader")
    assert registration.status_code == 201
    return UUID(registration.json()["user"]["id"]), _authorization(registration)


def accept(client, headers):
    ms = int(datetime.now(UTC).timestamp() * 1000) - 20000
    client.cookies.set("rr_analytics", f"v1.allow.{ms}", domain="getresearchradar.com")
    client.cookies.set("_ga", "GA1.1." + CLIENT, domain="getresearchradar.com")
    response = client.post(LINK, headers=headers, json={"session_id": ms // 1000})
    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    assert consent.RECEIPT in cookie and "HttpOnly" in cookie and "Secure" in cookie and "Domain" not in cookie


def collect(hits):
    def send(settings, body):
        hits.append(body)
        return 204
    return send


def test_defaults_and_calendar_boundaries(configured):
    assert not sender.ready(Settings())
    for update in ({"ga4_server_enabled": False}, {"ga4_api_secret": None}, {"environment": "test"},
                   {"frontend_base_url": "https://radar.example"}, {"radar_host_mode": "single"}):
        assert not sender.ready(configured.model_copy(update=update))
    start = datetime(2026, 8, 31, 16, tzinfo=UTC)
    end = datetime(2027, 2, 28, 16, tzinfo=UTC)
    value = f"rr_analytics=v1.allow.{int(start.timestamp() * 1000)}; _ga=GA1.1.{CLIENT}"

    def read(raw=value, now=start):
        return consent.choice(Request({"type": "http", "headers": [(b"cookie", raw.encode())]}), now)

    assert read().expires_at == end
    assert not read(now=end) and not read(now=start - timedelta(seconds=1))
    for raw in [value + "; " + value, value.replace("allow", "deny"), value.replace("v1", "v2"),
                value.replace(CLIENT, "malformed"), "", value + "; _ga=other"]:
        assert not read(raw)


def test_authenticated_link_and_single_browser_first(client, account, db_session_factory, configured):
    uid, headers = account
    assert client.post(LINK, json={}).status_code == 401
    assert client.post(LINK, json={}, headers=headers).status_code == 400
    assert client.post(LINK, json={}, headers={**headers, "origin": PUBLIC}).status_code == 403
    assert client.post(LINK, json={"user_id": str(uid)}, headers=headers).status_code == 422
    accept(client, headers)
    assert client.post("/api/v1/digests", json={}, headers=headers).status_code == 422
    created = client.post("/api/v1/digests", json=_digest_payload(), headers=headers)
    assert created.status_code == 201
    assert client.delete("/api/v1/digests/" + created.json()["id"], headers=headers).is_success
    assert client.post("/api/v1/digests", json=_digest_payload(), headers=headers).status_code == 201
    hits = []
    with db_session_factory() as db:
        assert sender.dispatch(db, configured, send=collect(hits))
        assert not sender.dispatch(db, configured, send=collect(hits))
        assert db.scalars(select(AccountMilestone)).one().user_id == uid
        assert db.scalars(select(AnalyticsEvent)).one().status == "sent"
    assert hits[0]["client_id"] == CLIENT
    event = hits[0]["events"][0]
    assert event["name"] == "first_digest_created" and set(event["params"]) == {"session_id"}
    assert str(uid) not in json.dumps(hits)
    assert "example.com" not in json.dumps(hits)


def test_no_backfill_or_replay_on_consent_change(client, account, db_session_factory, configured):
    uid, headers = account
    assert client.post("/api/v1/digests", json=_digest_payload(), headers=headers).status_code == 201
    accept(client, headers)
    assert client.post("/api/v1/digests", json=_digest_payload(), headers=headers).status_code == 201
    with db_session_factory() as db:
        assert not db.scalar(select(AnalyticsEvent))
        assert db.scalars(select(AccountMilestone)).one().user_id == uid
        events.digest_completed(db, run(uid))
        db.commit()
    assert client.post(WITHDRAW, headers={"origin": "https://other.example"}).status_code == 403
    assert client.post(WITHDRAW, headers={"origin": PUBLIC, **headers}).status_code == 403
    assert client.post(WITHDRAW, headers={"origin": "https://scientific-research-radar.webflow.io"}).status_code == 403
    response = client.post(WITHDRAW, headers={"origin": PUBLIC})
    assert response.status_code == 204 and "access-control-allow-origin" not in response.headers
    with db_session_factory() as db:
        assert not db.scalar(select(AnalyticsGrant))
        assert not db.scalar(select(AnalyticsEvent))
        assert len(db.scalars(select(AccountMilestone)).all()) == 2
    accept(client, headers)
    with db_session_factory() as db:
        events.digest_completed(db, run(uid))
        db.commit()
        assert not sender.dispatch(db, configured, send=collect([]))


def run(uid, **changes):
    return SimpleNamespace(**(dict(owner_id=uid, status="completed", completed_at=datetime.now(UTC),
        briefing=SimpleNamespace(executive_summary="private summary", content_markdown="private research"),
        quality_status="pass", quality_delivery_blocked=False, quality_config=None, trigger="scheduled") | changes))


def test_quality_release_without_email_and_rollback(client, account, db_session_factory, configured):
    uid, headers = account
    accept(client, headers)
    with db_session_factory() as db:
        for changes in ({"quality_status": "hold"}, {"quality_delivery_blocked": True}, {"status": "failed"},
                        {"briefing": None}, {"briefing": SimpleNamespace(executive_summary=" ", content_markdown="x")}):
            events.digest_completed(db, run(uid, **changes))
        assert not db.scalar(select(AccountMilestone))
        events.digest_completed(db, run(uid))
        db.rollback()
        assert not db.scalar(select(AccountMilestone))
        events.digest_completed(db, run(uid))
        events.digest_completed(db, run(uid, trigger="manual"))
        db.commit()
        hits = []
        assert sender.dispatch(db, configured, send=collect(hits))
        assert not sender.dispatch(db, configured, send=collect(hits))
        assert hits[0]["events"] == [{"name": "first_digest_completed", "params": {"run_trigger": "scheduled"}}]
        assert "private" not in json.dumps(hits)


@pytest.mark.parametrize("change", ["expired", "admin", "closed", "stale"])
def test_dispatch_rechecks_eligibility(change, client, account, db_session_factory, configured):
    uid, headers = account
    accept(client, headers)
    with db_session_factory() as db:
        events.digest_completed(db, run(uid))
        if change == "expired":
            db.scalar(select(AnalyticsGrant)).expires_at = datetime.now(UTC)
        if change == "admin":
            db.get(User, uid).role = "admin"
        if change == "closed":
            db.get(User, uid).is_active = False
        if change == "stale":
            db.scalar(select(AnalyticsEvent)).occurred_at -= timedelta(days=4)
        db.commit()
        hits = []
        assert sender.dispatch(db, configured, send=collect(hits))
        assert not hits and db.scalar(select(AnalyticsEvent)).status == "skipped"
        if change == "expired":
            sender.cleanup(db)
            assert not db.scalar(select(AnalyticsGrant)) and not db.scalar(select(AnalyticsEvent))


def test_failure_before_connect_vs_ambiguous_delivery(client, account, db_session_factory, configured, caplog):
    uid, headers = account
    accept(client, headers)
    with db_session_factory() as db:
        events.digest_completed(db, run(uid))
        db.commit()

        def offline(*_):
            raise sender.NotConnected()

        def lost(*_):
            raise TimeoutError("private secret")

        assert sender.dispatch(db, configured, send=offline)
        assert not sender.dispatch(db, configured, send=lost)
        event = db.scalar(select(AnalyticsEvent))
        assert event.status == "pending" and event.attempts == 1
        event.next_attempt_at = datetime.now(UTC)
        db.commit()
        assert sender.dispatch(db, configured, send=lost)
        assert event.status == "uncertain" and "private secret" not in caplog.text
        assert not sender.dispatch(db, configured, send=collect([]))


@pytest.fixture
def checkout(account, configured, monkeypatch, client, db_session_factory):
    uid, headers = account
    provider = LiveProvider()
    provider.client.settings = configured
    monkeypatch.setattr(billing, "StripeSandboxClient", lambda *args, **kwargs: provider.client)
    with db_session_factory() as db:
        db.add(SubscriptionPlanRevision(code="explorer", revision=1, change_note="Test plan",
               configuration={**configuration(), "state": "reviewed", "subscriber_visible": True}))
        db.add(SubscriptionAccessPolicy(user_id=uid, version=1, mode="sandbox", created_by=uid, change_note="Test"))
        db.commit()
    accept(client, headers)
    response = client.post("/api/v1/subscription/billing/checkout", headers=headers,
                           json={"code": "explorer", "revision": 1, "interval": "monthly"})
    assert response.status_code == 200, response.text
    with db_session_factory() as db:
        grant = db.scalar(select(AnalyticsGrant))
        assert grant.checkout_id == db.scalar(select(SandboxCheckout.id))
        assert not db.scalar(select(AnalyticsEvent))  # Redirect alone never counts.
        grant.linked_at -= timedelta(seconds=10)
        db.commit()
    sub = provider.complete()
    start = int(datetime.now(UTC).timestamp()) - 1
    sub.update(latest_invoice="in_sale", billing_cycle_anchor=start)
    sub["items"]["data"][0].update(current_period_start=start, current_period_end=start + 30 * 86400)
    value = invoice(sub, iid="in_sale", start=start)
    value.update(billing_reason="subscription_create", total=900, total_excluding_tax=750, payments={
        "has_more": False, "data": [{"object": "invoice_payment", "status": "paid", "livemode": False,
        "amount_paid": 900, "invoice": "in_sale", "currency": "eur",
        "payment": {"type": "payment_intent", "payment_intent": "pi_private"}}]})
    provider.invoices["in_sale"] = value
    return provider


def reconcile(db, provider):
    row = db.scalar(select(SandboxCheckout))
    billing.sync_attempt(db, provider.client, row)
    db.commit()


def refund_notice(client, key="re_first", amount=301, kind="refund.created", **overrides):
    obj = {"object": "refund", "id": key, "status": "succeeded", "currency": "eur", "amount": amount,
           "created": int(datetime.now(UTC).timestamp()), "payment_intent": "pi_private",
           "reason": "requested_by_customer", "metadata": {"notes": "private text"}, **overrides}
    body, headers = signed({"object": "event", "id": "evt_test", "livemode": True, "type": kind, "data": {"object": obj}})
    response = client.post("/api/v1/webhooks/stripe", content=body, headers=headers)
    assert response.status_code == 200
    return not response.json()["ignored"]


def test_reconciliation_one_purchase_and_signed_partial_refunds(checkout, configured, db_session_factory, client):
    hits = []
    with db_session_factory() as db:
        reconcile(db, checkout)
        reconcile(db, checkout)
        assert not refund_notice(client)
        assert sender.dispatch(db, configured, send=collect(hits), stripe=checkout.client)
        assert not sender.dispatch(db, configured, send=collect(hits), stripe=checkout.client)
        assert db.scalars(select(AnalyticsEvent)).one().status == "sent"
    sale = hits[0]["events"][0]
    params = sale["params"]
    transaction = params["transaction_id"]
    assert UUID(transaction).version == 4 and sale["name"] == "purchase"
    assert params == {"transaction_id": transaction, "value": 7.5, "tax": 1.5, "currency": "EUR",
                      "plan_tier": "explorer", "billing_interval": "monthly",
                      "items": [{"item_id": "explorer_monthly", "item_name": "Explorer", "price": 7.5, "quantity": 1}]}
    assert client.post("/api/v1/webhooks/stripe", content=b"{}").status_code == 400
    assert not refund_notice(client, status="pending")
    assert not refund_notice(client, status="failed")
    assert not refund_notice(client, payment_intent="pi_unrelated")
    assert not refund_notice(client, currency="usd")
    assert refund_notice(client, kind="refund.updated")
    assert not refund_notice(client)
    assert not refund_notice(client, key="re_excess", amount=600)
    assert refund_notice(client, key="re_rest", amount=599)
    with db_session_factory() as db:
        while sender.dispatch(db, configured, send=collect(hits), stripe=checkout.client):
            pass
    assert len(hits) == 3
    refunds = [hit["events"][0] for hit in hits[1:]]
    assert all(r["name"] == "refund" and r["params"]["transaction_id"] == transaction for r in refunds)
    assert sum(r["params"]["tax"] for r in refunds) == 1.5
    assert sum(r["params"]["value"] for r in refunds) == 7.5
    for private in ("in_sale", "private", "re_first", "requested_by_customer", "re_rest", "example.com"):
        assert private not in json.dumps(hits)


@pytest.mark.parametrize("reason", ["renewal", "upgrade", "wrong_payment", "unknown_tax", "inactive", "zero", "late"])
def test_exclude_non_acquisitions(checkout, configured, db_session_factory, reason):
    value = checkout.invoices["in_sale"]
    if reason == "renewal":
        value["billing_reason"] = "subscription_cycle"
    elif reason == "upgrade":
        value["billing_reason"] = "subscription_update"
    elif reason == "wrong_payment":
        value["payments"]["data"][0]["invoice"] = "in_other"
    elif reason == "unknown_tax":
        value["total_excluding_tax"] = None
    elif reason == "inactive":
        checkout.subscriptions["sub_1"]["status"] = "incomplete"
    elif reason == "zero":
        value.update(amount_paid=0, amount_due=0)
    elif reason == "late":
        value["status_transitions"]["paid_at"] -= 3600
    hits = []
    with db_session_factory() as db:
        reconcile(db, checkout)
        sender.dispatch(db, configured, send=collect(hits), stripe=checkout.client)
    assert not hits


def test_worker_polling_and_account_closure(client, account, db_session_factory, configured):
    from app.services.account_closure_service import request_closure
    from test_digest_runs import RecordingRadarClient, _create_digest, _execute_next, _override_runner
    from test_digests import PASSWORD

    uid, headers = account
    accept(client, headers)
    digest = _create_digest(client, headers)
    model = RecordingRadarClient()
    _override_runner(model)
    path = f"/api/v1/digests/{digest['id']}/runs"
    queued = client.post(path, headers=headers)
    assert queued.status_code == 202
    _execute_next(db_session_factory, model)
    for _ in range(3):
        result = client.get(path + "/" + queued.json()["id"], headers=headers)
        assert result.json()["status"] == "completed"
    with db_session_factory() as db:
        rows = list(db.scalars(select(AnalyticsEvent).order_by(AnalyticsEvent.occurred_at)))
        assert [row.name for row in rows] == ["first_digest_created", "first_digest_completed"]
        assert rows[1].run_trigger == "manual" and rows[1].session_id is None
        request_closure(db, actor=db.get(User, uid), target_id=uid, password=PASSWORD)
        assert not db.scalar(select(AnalyticsGrant)) and not db.scalar(select(AnalyticsEvent))
        assert not sender.dispatch(db, configured, send=collect([]))


def test_other_browser_cannot_use_or_revoke_grant(client, account, db_session_factory, configured):
    uid, headers = account
    accept(client, headers)
    client.cookies.clear()
    assert client.post(WITHDRAW).status_code == 204
    assert client.post("/api/v1/digests", json=_digest_payload(), headers=headers).status_code == 201
    with db_session_factory() as db:
        assert db.scalar(select(AnalyticsGrant)).user_id == uid
        assert not db.scalar(select(AnalyticsEvent))


def test_transport_uses_fixed_https_origin_and_no_redirects(monkeypatch, configured, caplog):
    calls = []

    class Connection:
        def __init__(self, host, timeout):
            assert host == "www.google-analytics.com" and timeout <= 5

        def connect(self):
            pass

        def request(self, method, url, data, headers):
            calls.append(method)
            assert url.startswith("/mp/collect?measurement_id=" + sender.MEASUREMENT)
            assert "api_secret=fake-test-only" in url
            assert headers["Content-Type"] == "application/json" and json.loads(data) == {"synthetic": True}

        def getresponse(self):
            return SimpleNamespace(status=307)

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(sender, "HTTPSConnection", Connection)
    assert sender.post(configured, {"synthetic": True}) == 307
    assert calls == ["POST", "closed"] and "fake-test-only" not in caplog.text
    with pytest.raises(RuntimeError):
        sender.post(Settings(), {})
    assert calls == ["POST", "closed"]


def test_withdrawal_between_claim_and_send(client, account, db_session_factory, configured):
    from sqlalchemy import event

    uid, headers = account
    accept(client, headers)
    with db_session_factory() as db:
        events.digest_completed(db, run(uid))
        db.commit()

        @event.listens_for(db, "after_commit", once=True)
        def revoke(_):
            assert client.post(WITHDRAW).status_code == 204

        hits = []
        assert sender.dispatch(db, configured, send=collect(hits))
        assert not hits
        assert not db.scalar(select(AnalyticsEvent))



def test_pending_refund_uses_verified_success_time(checkout, configured, db_session_factory, client):
    hits = []
    with db_session_factory() as db:
        reconcile(db, checkout)
        assert sender.dispatch(db, configured, send=collect(hits), stripe=checkout.client)
        db.scalar(select(AnalyticsGrant)).linked_at -= timedelta(days=6)
        db.scalar(select(AnalyticsEvent)).occurred_at -= timedelta(days=5)
        db.commit()
    stamp = int(datetime.now(UTC).timestamp())
    obj = {"object": "refund", "id": "re_slow", "amount": 900, "status": "succeeded", "currency": "eur",
           "created": stamp - 4 * 86400, "payment_intent": "pi_private"}
    notice = {"object": "event", "id": "evt_slow", "livemode": True, "created": stamp, "type": "refund.updated",
              "data": {"object": obj, "previous_attributes": {"status": "pending"}}}
    body, headers = signed(notice)
    assert client.post("/api/v1/webhooks/stripe", content=body, headers=headers).status_code == 200
    with db_session_factory() as db:
        assert sender.dispatch(db, configured, send=collect(hits))
    assert hits[-1]["events"][0]["name"] == "refund" and hits[-1]["timestamp_micros"] == stamp * 1_000_000


def test_optional_capture_failure_preserves_product_transaction(client, account, db_session_factory, monkeypatch):
    uid, headers = account
    accept(client, headers)

    def fail(*args):
        raise RuntimeError("Simulated analytics failure")

    monkeypatch.setattr(events, "first", fail)
    created = client.post("/api/v1/digests", json=_digest_payload(), headers=headers)
    assert created.status_code == 201 and created.json()["owner_id"] == str(uid)
    assert client.get("/api/v1/digests", headers=headers).json()["total"] == 1
    with db_session_factory() as db:
        assert not db.scalar(select(AnalyticsEvent))
