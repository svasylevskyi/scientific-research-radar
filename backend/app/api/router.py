from app.api.routes import analytics
from app.api.routes import admin_subscriptions, contact, account_closure
from app.api.routes import research_quality
from app.api.routes import benchmark_review
from app.api.routes import claim_reviews
from app.api.routes import public_content, admin_content
from fastapi import APIRouter, Depends
from app.api.security import guard_request

from app.api.routes import admin_spending, admin_pricing, admin_digests, admin_users, auth, digest_runs, digests, users

api_router = APIRouter(dependencies=[Depends(guard_request)])
api_router.include_router(analytics.router, prefix="/analytics", tags=["analytics"])
api_router.include_router(account_closure.router, tags=["account closure"])
api_router.include_router(claim_reviews.router, prefix="/admin/research-quality/claim-reviews", tags=["administration", "research quality"])
api_router.include_router(benchmark_review.router, prefix="/admin/research-quality/benchmarks", tags=["administration", "research quality"])
api_router.include_router(research_quality.router, prefix="/admin/research-quality", tags=["administration", "research quality"])
api_router.include_router(public_content.router, prefix="/content", tags=["content"])
api_router.include_router(admin_content.router, prefix="/admin/content-pages", tags=["administration", "content"])
api_router.include_router(contact.router, prefix="/contact", tags=["contact"])
api_router.include_router(contact.admin_router, prefix="/admin/messages", tags=["administration", "contact"])
api_router.include_router(auth.router, prefix="/auth", tags=["authentication"])
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(digests.router, prefix="/digests", tags=["digests"])
api_router.include_router(
    digest_runs.router,
    prefix="/digests/{digest_id}/runs",
    tags=["digest runs"],
)
api_router.include_router(
    digest_runs.active_router,
    prefix="/digest-runs",
    tags=["digest runs"],
)
api_router.include_router(admin_users.router, prefix="/admin/users", tags=["administration"])
api_router.include_router(
    admin_digests.router,
    prefix="/admin/digests",
    tags=["administration", "digests"],
)

api_router.include_router(admin_pricing.router, prefix="/admin/pricing", tags=["administration", "pricing"])

api_router.include_router(admin_spending.router, prefix="/admin/spending", tags=["administration", "spending"])

api_router.include_router(admin_subscriptions.router, prefix="/admin/subscription-plans", tags=["administration", "subscriptions"])

from app.api.routes import stripe_sandbox
api_router.include_router(stripe_sandbox.router, prefix="/admin/subscription-testing", tags=["administration", "sandbox billing"])

from app.api.routes import subscription_observation
api_router.include_router(subscription_observation.router, prefix='/admin/subscription-observation', tags=['administration', 'subscriptions'])

from app.api.routes import billing_sync
api_router.include_router(billing_sync.router, prefix='/admin/billing-sync', tags=['administration', 'sandbox billing'])

from app.api.routes import subscription_access
api_router.include_router(subscription_access.router, prefix='/subscription', tags=['subscriptions'])
api_router.include_router(subscription_access.admin_router, prefix='/admin/subscription-access', tags=['administration', 'subscriptions'])

from app.api.routes import subscriber_billing
api_router.include_router(subscriber_billing.router, prefix='/subscription', tags=['subscriptions'])
