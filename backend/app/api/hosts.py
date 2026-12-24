"""Bind requests and both kinds of session token to one configured origin."""
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.core.config import Settings, get_settings


def request_origin(request: Request) -> str:
    # Caddy terminates TLS and forwards Host. Never build outbound links from it.
    host = request.headers.get("host", "").lower().removesuffix(":443")
    return f"https://{host}"


def request_settings(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Settings:
    if settings.radar_host_mode == "single":
        return settings

    origin = request_origin(request)
    path = request.url.path.rstrip("/")
    # Webflow is an allowed origin for contact submissions, never an API host.
    if origin == settings.workspace_base_url:
        allowed = not path.startswith("/api/v1/admin/")
    elif origin == settings.admin_base_url:
        allowed = (
            path.startswith("/api/v1/admin/")
            or path in {"/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/logout"}
            or request.method == "GET" and path == "/api/v1/users/me"
        )
    else:
        raise HTTPException(400, "Unrecognized application host")
    if not allowed:
        raise HTTPException(404, "Not found")

    # A request-local copy keeps concurrent requests and the cached settings independent.
    return settings.model_copy(update={"jwt_audience": f"{settings.jwt_audience}:{origin}"})
