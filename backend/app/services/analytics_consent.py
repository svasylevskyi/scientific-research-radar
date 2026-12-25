"""The shared browser choice is purpose-specific. It never grants account access."""
import calendar
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.analytics import AnalyticsGrant
from app.models.user import User, UserRole

RECEIPT = "__Host-rr-withdraw"
CLIENT_ID = re.compile(r"[0-9]{1,12}\.[0-9]{9,12}")


def enabled(settings: Settings) -> bool:
    return (settings.ga4_server_enabled and settings.environment == "production"
            and settings.radar_host_mode == "split"
            and settings.frontend_base_url == "https://getresearchradar.com")


def eligible(user: User) -> bool:
    return (user.is_active and user.role == UserRole.USER and not user.is_super_admin
            and user.closure_requested_at is None)


def cookie(request: Request, key: str) -> str:
    values = [part.strip().partition("=")[2] for header in request.headers.getlist("cookie")
              for part in header.split(";") if part.strip().partition("=")[0] == key]
    return values[0] if len(values) == 1 else ""


def receipt(request: Request) -> UUID | None:
    try:
        return UUID(cookie(request, RECEIPT))
    except ValueError:
        return None


@dataclass(frozen=True)
class Choice:
    choice_ms: int
    expires_at: datetime
    client_id: str


def choice(request: Request, now: datetime) -> Choice | None:
    match = re.fullmatch(r"v1\.allow\.([0-9]{13})", cookie(request, "rr_analytics"))
    ga = re.fullmatch(r"GA1\.[0-9]+\.(.+)", cookie(request, "_ga"))
    if not match or not ga or not CLIENT_ID.fullmatch(ga[1]):
        return None
    ms = int(match[1])
    start = datetime.fromtimestamp(ms / 1000, UTC)
    year, month = divmod(start.month - 1 + 6, 12)
    year += start.year
    month += 1
    end = start.replace(year=year, month=month, day=min(start.day, calendar.monthrange(year, month)[1]))
    return Choice(ms, end, ga[1]) if start <= now < end else None


def current(db: Session, user_id: UUID, at: datetime) -> AnalyticsGrant | None:
    grant = db.scalar(select(AnalyticsGrant).where(AnalyticsGrant.user_id == user_id))
    if (grant and grant.version == "v1" and grant.linked_at <= at < grant.expires_at
            and grant.expires_at > datetime.now(UTC) and CLIENT_ID.fullmatch(grant.client_id)):
        user = db.get(User, user_id)
        if user and eligible(user):
            return grant
    return None


def link(db: Session, user: User, accepted: Choice, session_id: int | None,
         old: UUID | None, now: datetime) -> AnalyticsGrant | None:
    # Serialize concurrent tabs. A browser changing accounts cannot leave its old
    # attribution active. A fresh choice also invalidates the entire previous queue.
    owner = db.scalar(select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True))
    if not owner or not eligible(owner):
        return None
    if old:
        db.execute(delete(AnalyticsGrant).where(AnalyticsGrant.id == old, AnalyticsGrant.user_id != user.id))
    grant = db.scalar(select(AnalyticsGrant).where(AnalyticsGrant.user_id == user.id).with_for_update())
    if grant and grant.choice_ms > accepted.choice_ms:
        return None
    if grant and (grant.choice_ms != accepted.choice_ms or grant.client_id != accepted.client_id):
        db.delete(grant)
        db.flush()
        grant = None
    if not grant:
        grant = AnalyticsGrant(id=uuid4(), user_id=user.id, version="v1", choice_ms=accepted.choice_ms,
                               linked_at=now, expires_at=accepted.expires_at, client_id=accepted.client_id)
        db.add(grant)
    if session_id and 0 <= now.timestamp() - session_id < timedelta(minutes=30).total_seconds():
        grant.session_id = session_id
    return grant


def bind_browser(db: Session, request: Request, settings: Settings) -> None:
    """Bind the browser only on the request allocating a digest or a new checkout."""
    if enabled(settings) and request.headers.get("origin") == settings.workspace_base_url:
        db.info["analytics_browser"] = (receipt(request), choice(request, datetime.now(UTC)))


def matches_browser(db: Session, grant: AnalyticsGrant) -> bool:
    token, preference = db.info.get("analytics_browser", (None, None))
    return (token == grant.id and preference is not None
            and preference.choice_ms == grant.choice_ms and preference.client_id == grant.client_id)
