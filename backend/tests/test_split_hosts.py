"""Exercise the two application hosts and reject requests addressed to the public site."""
import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.main import app
from app.services.stripe_sandbox_service import billing_return_url
from app.services.super_admin_service import ensure_super_admin
from test_auth import REGISTER_PAYLOAD
from test_stripe_sandbox import event, signed

PUBLIC = "https://radar.example"
WORKSPACE = "https://workspace.radar.example"
ADMIN = "https://admin.radar.example"


@pytest.fixture
def split(client):
    settings = Settings(
        radar_host_mode="split", frontend_base_url=PUBLIC, refresh_cookie_secure=True,
        stripe_webhook_secret="whsec_testing",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    client.base_url = WORKSPACE
    return settings


@pytest.mark.parametrize("url", [
    "http://radar.example", "https://radar.example/app", "https://radar.example:8080",
    "https://127.0.0.1", "https://*.example", "https://bad..example",
])
def test_split_requires_bare_https_domain(url):
    with pytest.raises(ValidationError):
        Settings(radar_host_mode="split", frontend_base_url=url, refresh_cookie_secure=True)


def test_single_host_is_default_and_split_urls_are_explicit(split):
    single = Settings(frontend_base_url=PUBLIC)
    assert single.workspace_base_url == single.admin_base_url == PUBLIC
    assert split.workspace_base_url == WORKSPACE
    assert split.admin_base_url == ADMIN
    assert billing_return_url(split, True) == WORKSPACE + "/radar/subscription"
    assert billing_return_url(split, False) == ADMIN + "/admin/subscription-testing"
    with pytest.raises(ValidationError):
        Settings(frontend_base_url=PUBLIC, radar_host_mode="split", refresh_cookie_secure=False)


def test_public_domain_is_no_longer_an_application_host(client, split):
    for path in ("/content/about", "/subscription/plans", "/users/me"):
        assert client.get(PUBLIC + "/api/v1" + path).status_code == 400
    for path in ("/contact", "/webhooks/stripe", "/webhooks/stripe-sandbox", "/auth/login"):
        result = client.post(PUBLIC + "/api/v1" + path, headers={"Origin": PUBLIC}, json={})
        assert result.status_code == 400
        assert result.json()["detail"] == "Unrecognized application host"
    assert client.get("https://other.example/api/v1/users/me").status_code == 400


def test_workspace_catalogue_and_signed_webhooks(client, split):
    assert client.get(WORKSPACE + "/api/v1/content/about").status_code == 200
    assert client.get(WORKSPACE + "/api/v1/subscription/plans").status_code == 200
    body, signature = signed(event({}, event_type="test.unhandled"))
    for endpoint in ("stripe", "stripe-sandbox"):
        url = WORKSPACE + "/api/v1/webhooks/" + endpoint
        result = client.post(url, content=b"{}")
        assert result.status_code == 400
        assert "signature" in result.json()["detail"]
        verified = client.post(url, content=body, headers=signature)
        assert verified.status_code == 200 and verified.json()["received"] is True
    assert client.post(ADMIN + "/api/v1/webhooks/stripe").status_code == 404


def test_registration_recovery_and_origin_isolation(client, split):
    for origin in (PUBLIC, ADMIN, "https://elsewhere.example"):
        response = client.post("/api/v1/auth/register", headers={"Origin": origin}, json=REGISTER_PAYLOAD)
        assert response.status_code == 403
    assert client.post("/api/v1/auth/refresh", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert client.post(ADMIN + "/api/v1/auth/register", json=REGISTER_PAYLOAD).status_code == 404
    client.headers["origin"] = WORKSPACE
    registration = client.register_verified(json=REGISTER_PAYLOAD)
    assert registration.status_code == 201
    bearer = {"Authorization": "Bearer " + registration.json()["access_token"]}
    assert client.get("/api/v1/users/me", headers=bearer).status_code == 200
    assert client.get(ADMIN + "/api/v1/admin/users", headers=bearer).status_code == 401
    cookie = registration.headers["set-cookie"].lower()
    assert "domain=" not in cookie and "secure" in cookie and "httponly" in cookie
    assert "path=/api/v1/auth" in cookie
    assert client.post("/api/v1/auth/forgot-password", json={"email": REGISTER_PAYLOAD["email"]}).status_code == 202
    assert WORKSPACE + "/radar/reset-password#token=" in client.outbox[-1].text
    response = client.post(ADMIN + "/api/v1/auth/login", headers={"Origin": ADMIN},
                           json={key: REGISTER_PAYLOAD[key] for key in ("email", "password")})
    assert response.status_code == 401 and "set-cookie" not in response.headers


def test_even_admin_credentials_issue_independent_sessions(client, split, db_session_factory):
    with db_session_factory() as db:
        ensure_super_admin(db, split)
    credentials = {"email": str(split.super_admin_email), "password": split.super_admin_password}
    logins = {}
    for host in (WORKSPACE, ADMIN):
        result = client.post(host + "/api/v1/auth/login", headers={"Origin": host}, json=credentials)
        assert result.status_code == 200
        logins[host] = result
    cookie = split.refresh_cookie_name
    for host, other in ((ADMIN, WORKSPACE), (WORKSPACE, ADMIN)):
        bearer = {"Authorization": "Bearer " + logins[host].json()["access_token"]}
        assert client.get(host + "/api/v1/users/me", headers=bearer).status_code == 200
        assert client.get(other + "/api/v1/users/me", headers=bearer).status_code == 401
        expected = 200 if host == ADMIN else 404
        assert client.get(host + "/api/v1/admin/users", headers=bearer).status_code == expected
        copied = {"Cookie": f"{cookie}={logins[host].cookies[cookie]}"}
        assert client.post(other + "/api/v1/auth/refresh", headers=copied).status_code == 401
    # Failed refresh clears the browser cookie, but cannot revoke a different audience.
    for host in (ADMIN, WORKSPACE):
        client.cookies.set(cookie, logins[host].cookies[cookie], domain=host.removeprefix("https://"), path="/api/v1/auth")
    assert client.post(ADMIN + "/api/v1/auth/logout").status_code == 200
    assert client.post(ADMIN + "/api/v1/auth/refresh").status_code == 401
    assert client.post(WORKSPACE + "/api/v1/auth/refresh").status_code == 200
