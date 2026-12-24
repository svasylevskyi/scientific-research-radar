"""The public site's only cross-origin operation is anonymous contact submission."""
from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.hosts import request_origin
from app.core.config import Settings, get_settings


def contact_origins(settings: Settings) -> tuple[str, ...]:
    # Never authorize the hosted preview against other Radar installations.
    if settings.frontend_base_url == "https://getresearchradar.com":
        return (settings.frontend_base_url, "https://scientific-research-radar.webflow.io")
    return (settings.frontend_base_url,)


def is_contact_endpoint(request: Request, settings: Settings) -> bool:
    return (
        settings.radar_host_mode == "split"
        and request.url.path == "/api/v1/contact"
        and request_origin(request) == settings.workspace_base_url
    )


def allows_public_contact(request: Request, settings: Settings) -> bool:
    return (
        request.method == "POST"
        and is_contact_endpoint(request, settings)
        and request.headers.get("origin") in contact_origins(settings)
        and request.headers.get("content-type", "").partition(";")[0].strip().lower() == "application/json"
        and "authorization" not in request.headers
        and "cookie" not in request.headers
    )


class RadarCORSMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.settings = get_settings()
        self.default = CORSMiddleware(
            app, allow_origins=[] if self.settings.radar_host_mode == "split" else self.settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Radar-Request"],
            expose_headers=["Retry-After", "X-Radar-Rate-Limit-Scope", "X-Radar-Retryable"],
        )
        self.contact = CORSMiddleware(
            app, allow_origins=contact_origins(self.settings), allow_methods=["POST"],
            allow_headers=["Content-Type"], allow_credentials=False, expose_headers=["Retry-After"],
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] == "http" and scope["method"] in {"POST", "OPTIONS"}
                and is_contact_endpoint(Request(scope), self.settings)):
            await self.contact(scope, receive, send)
        else:
            await self.default(scope, receive, send)
