"""Use the production host names in-process, with an isolated test database."""
import pytest
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.main import app
from app.models.contact_message import ContactMessage
from app.services.rate_limit_service import POLICIES

PUBLIC = "https://getresearchradar.com"
PREVIEW = "https://scientific-research-radar.webflow.io"
WORKSPACE = "https://workspace.getresearchradar.com"
ADMIN = "https://admin.getresearchradar.com"
CONTACT = WORKSPACE + "/api/v1/contact"
PAYLOAD = {"name": " Visitor ", "email": "visitor@example.com", "message": " Test inquiry "}


@pytest.fixture
def split_site(client, monkeypatch):
    settings = Settings(radar_host_mode="split", frontend_base_url=PUBLIC, refresh_cookie_secure=True)
    app.dependency_overrides[get_settings] = lambda: settings
    # The CORS policy is built once, outside FastAPI's request dependencies.
    monkeypatch.setattr("app.api.contact_cors.get_settings", lambda: settings)
    monkeypatch.setattr(app, "middleware_stack", None)
    return client


def preflight(client, url=CONTACT, origin=PREVIEW, method="POST", headers="content-type"):
    return client.options(url, headers={
        "Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers,
    })


@pytest.mark.parametrize("origin", [PREVIEW, PUBLIC])
def test_contact_delivery_and_limits(split_site, db_session_factory, monkeypatch, origin):
    client = split_site
    check = preflight(client, origin=origin)
    assert check.status_code == 200
    assert check.headers["access-control-allow-methods"] == "POST"
    assert "authorization" not in check.headers["access-control-allow-headers"].lower()
    monkeypatch.setitem(POLICIES, "contact-ip", (2, 3600))
    headers = {"Origin": origin}
    bad = client.post(CONTACT, headers=headers, json={**PAYLOAD, "message": " "})
    assert bad.status_code == 422
    sent = client.post(CONTACT, headers=headers, json=PAYLOAD)
    assert sent.status_code == 201 and set(sent.json()) == {"message"}
    limited = client.post(CONTACT, headers=headers, json=PAYLOAD)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    assert "Retry-After" in limited.headers["access-control-expose-headers"]
    for response in (check, bad, sent, limited):
        assert response.headers["access-control-allow-origin"] == origin
        assert "access-control-allow-credentials" not in response.headers
        assert "set-cookie" not in response.headers
        assert "Origin" in response.headers["vary"]
    with db_session_factory() as db:
        message = db.scalars(select(ContactMessage)).one()
        assert (message.name, message.email, message.message) == ("Visitor", PAYLOAD["email"], "Test inquiry")
        assert message.user_id is None and message.reviewed_at is None


def test_no_cross_origin_access_to_other_routes_or_credentials(split_site, db_session_factory):
    client = split_site
    for url in (PUBLIC + "/api/v1/contact", ADMIN + "/api/v1/contact", WORKSPACE + "/api/v1/auth/login",
                WORKSPACE + "/api/v1/users/me", ADMIN + "/api/v1/admin/messages"):
        assert "access-control-allow-origin" not in preflight(client, url).headers
    for origin in ("null", "https://other.webflow.io", PREVIEW + ".example", ADMIN):
        assert "access-control-allow-origin" not in preflight(client, origin=origin).headers
        response = client.post(CONTACT, headers={"Origin": origin}, json=PAYLOAD)
        assert response.status_code == 403 and "access-control-allow-origin" not in response.headers
    assert preflight(client, method="DELETE").status_code == 400
    assert preflight(client, headers="content-type,authorization").status_code == 400
    for extra in ({"Authorization": "Bearer synthetic"}, {"Cookie": "session=test"}):
        assert client.post(CONTACT, headers={"Origin": PREVIEW, **extra}, json=PAYLOAD).status_code == 403
    headers = {"Origin": PREVIEW}
    assert client.post(CONTACT, headers=headers, data=PAYLOAD).status_code == 403
    assert client.post(WORKSPACE + "/api/v1/auth/login", headers=headers, json={}).status_code == 403
    assert client.post(PUBLIC + "/api/v1/contact", headers=headers, json=PAYLOAD).status_code == 400
    with db_session_factory() as db:
        assert db.scalar(select(ContactMessage)) is None


def test_single_host_has_no_webflow_exception(client):
    assert "access-control-allow-origin" not in preflight(client).headers
    assert client.post(CONTACT, headers={"Origin": PREVIEW}, json=PAYLOAD).status_code == 403
