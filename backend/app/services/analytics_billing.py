"""One private mapping per reported invoice. No entitlement or Stripe writes."""
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.analytics import AnalyticsEvent, AnalyticsGrant
from app.models.billing_invoice import BillingInvoice
from app.models.stripe_sandbox import SandboxCheckout
from app.services import analytics_consent as consent
from app.services.billing_payment_rules import ref, subscription_id
from app.services.billing_provider import StripeSandboxClient, identifier

REFUND_EVENTS = {"refund.created", "refund.updated"}


def verify_sale(db: Session, sale: AnalyticsEvent, client: StripeSandboxClient) -> bool:
    """Resolve the actual payment and net price independently of billing processing."""
    invoice = db.get(BillingInvoice, sale.source_id)
    checkout = db.get(SandboxCheckout, invoice.checkout_id) if invoice else None
    grant = db.get(AnalyticsGrant, sale.grant_id)
    if (not invoice or not checkout or not checkout.livemode or not grant or grant.user_id != checkout.user_id
            or not checkout.customer_id or not checkout.subscription_id or not client.settings.stripe_livemode):
        return False
    path = "invoices/" + identifier(invoice.id, "in_") + "?expand[]=payments"
    value = client.request("GET", path)
    gross, net = sale.gross_minor, value.get("total_excluding_tax")
    if (value.get("object") != "invoice" or value.get("id") != invoice.id
            or value.get("livemode") is not True or value.get("currency") != "eur"
            or ref(value.get("customer")) != checkout.customer_id or subscription_id(value) != checkout.subscription_id
            or value.get("billing_reason") != "subscription_create" or value.get("status") != "paid"
            or value.get("amount_paid") != gross or value.get("total") != gross or value.get("amount_shipping", 0)
            or not gross or type(net) is not int or not 0 < net <= gross):
        return False
    payments = value.get("payments") or {}
    if payments.get("has_more") is not False:
        return False
    paid = [p for p in payments.get("data", []) if p.get("status") == "paid"]
    if len(paid) != 1:
        return False
    payment = paid[0]
    if (payment.get("object") != "invoice_payment" or payment.get("livemode") is not True
            or ref(payment.get("invoice")) != invoice.id or payment.get("currency") != "eur"
            or payment.get("amount_paid") != gross):
        return False
    detail = payment.get("payment") or {}
    kind = detail.get("type")
    if kind not in {"payment_intent", "charge"}:
        return False
    sale.payment_id = identifier(ref(detail.get(kind)), "pi_" if kind == "payment_intent" else "ch_")
    sale.tax_minor = gross - net
    return True


def refund(db: Session, settings: Settings, event: dict) -> bool:
    """Called only after signature and mode verification. Ignore pending or unrelated adjustments."""
    if (not consent.enabled(settings) or not settings.stripe_livemode or event.get("livemode") is not True
            or event.get("type") not in REFUND_EVENTS):
        return False
    data = event.get("data")
    if not isinstance(data, dict):
        return False
    obj = data.get("object")
    if (not isinstance(obj, dict) or obj.get("object") != "refund" or obj.get("status") != "succeeded"
            or obj.get("currency") != "eur" or obj.get("livemode", True) is not True):
        return False
    amount, key, stamp = obj.get("amount"), obj.get("id"), obj.get("created")
    now = datetime.now(UTC)
    if (type(amount) is not int or amount <= 0 or type(stamp) is not int or not 0 < stamp <= now.timestamp()
            or not isinstance(key, str) or not key.startswith("re_") or len(key) > 255):
        return False
    created = datetime.fromtimestamp(stamp, UTC)
    # A payment provider can take days to finish a pending refund. Timestamp the
    # signed transition to success, never an unrelated later metadata update.
    changes = data.get("previous_attributes")
    previous_status = changes.get("status") if isinstance(changes, dict) else None
    if event["type"] == "refund.updated" and previous_status in ("pending", "requires_action"):
        confirmed = event.get("created")
        if type(confirmed) is not int or not stamp <= confirmed <= now.timestamp():
            return False
        stamp = confirmed
    at = datetime.fromtimestamp(stamp, UTC)
    refs = [value for field in ("payment_intent", "charge")
            if isinstance(value := ref(obj.get(field)), str) and len(value) <= 255]
    sale = db.scalar(select(AnalyticsEvent).where(AnalyticsEvent.name == "purchase",
                     AnalyticsEvent.payment_id.in_(refs), AnalyticsEvent.status == "sent").with_for_update())
    if (not sale or not sale.gross_minor or sale.tax_minor is None or created < sale.occurred_at
            or db.scalar(select(AnalyticsEvent.id).where(AnalyticsEvent.source_id == key))):
        return False
    grant = db.get(AnalyticsGrant, sale.grant_id)
    if not grant or consent.current(db, grant.user_id, at) != grant:
        return False
    # Serialize partial adjustments on the sale. Round cumulative tax once so
    # several partial refunds together can never exceed the original tax.
    previous, tax = db.execute(select(func.coalesce(func.sum(AnalyticsEvent.gross_minor), 0),
                                      func.coalesce(func.sum(AnalyticsEvent.tax_minor), 0))
                               .where(AnalyticsEvent.purchase_id == sale.id)).one()
    if previous + amount > sale.gross_minor:
        return False
    cumulative = ((previous + amount) * sale.tax_minor + sale.gross_minor // 2) // sale.gross_minor
    db.add(AnalyticsEvent(grant_id=grant.id, name="refund", occurred_at=at, purchase_id=sale.id,
                          source_id=key, gross_minor=amount, tax_minor=cumulative - tax,
                          tier=sale.tier, interval=sale.interval))
    return True
