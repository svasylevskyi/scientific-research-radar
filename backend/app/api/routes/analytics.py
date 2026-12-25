"""Link a consenting workspace browser. The opaque host cookie can only revoke."""
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete

from app.api.dependencies import AppSettings, CurrentUser, DbSession
from app.models.analytics import AnalyticsGrant
from app.services import analytics_consent as consent

router = APIRouter()


class BrowserSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: int | None = Field(default=None, strict=True, ge=1, le=9_999_999_999)


@router.post("/link", status_code=204)
def link(request: Request, response: Response, body: BrowserSession, user: CurrentUser,
         db: DbSession, settings: AppSettings) -> None:
    if (not consent.enabled(settings) or request.headers.get("origin") != settings.workspace_base_url
            or not consent.eligible(user)):
        raise HTTPException(403, "Analytics linking is unavailable.")
    now = datetime.now(UTC)
    accepted = consent.choice(request, now)
    if not accepted:
        raise HTTPException(400, "A current browser choice and client are required.")
    grant = consent.link(db, user, accepted, body.session_id, consent.receipt(request), now)
    if not grant:
        raise HTTPException(403, "Analytics linking is unavailable.")
    db.commit()
    response.set_cookie(consent.RECEIPT, str(grant.id), expires=grant.expires_at,
                        secure=True, httponly=True, samesite="lax", path="/")


@router.post("/withdraw", status_code=204)
def withdraw(request: Request, response: Response, db: DbSession, settings: AppSettings) -> None:
    if (settings.radar_host_mode != "split" or "authorization" in request.headers
            or request.headers.get("origin") not in {settings.workspace_base_url, settings.frontend_base_url}):
        raise HTTPException(403, "Invalid withdrawal origin.")
    token = consent.receipt(request)
    if token:
        db.execute(delete(AnalyticsGrant).where(AnalyticsGrant.id == token))
        db.commit()
    response.delete_cookie(consent.RECEIPT, secure=True, httponly=True, samesite="lax", path="/")
