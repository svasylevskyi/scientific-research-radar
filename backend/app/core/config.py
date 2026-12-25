from functools import lru_cache
import re
from typing import Literal

from pydantic import EmailStr, Field, SecretStr, model_validator, field_validator
from urllib.parse import urlsplit
from pydantic_settings import BaseSettings, SettingsConfigDict
from app.db.url import validate_database_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Scientific Research Radar API"
    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://radar:radar-local-only@127.0.0.1:5433/radar"

    @field_validator("database_url")
    @classmethod
    def validate_database(cls, value: str) -> str:
        return validate_database_url(value)

    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=15, ge=1, le=60)
    email_from: EmailStr | None = None
    frontend_base_url: str = "http://localhost:5173"
    radar_host_mode: Literal["single", "split"] = "single"
    ga4_server_enabled: bool = False
    ga4_api_secret: SecretStr | None = None
    scheduler_poll_seconds: float = Field(default=10, ge=1, le=300)

    @field_validator("frontend_base_url")
    @classmethod
    def validate_frontend_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("FRONTEND_BASE_URL must be an HTTP(S) URL without credentials, query, or fragment")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_split_hosts(self) -> "Settings":
        if self.radar_host_mode == "split":
            # Caddy uses this same bare DNS name for all three HTTPS sites.
            host = urlsplit(self.frontend_base_url).hostname or ""
            if (self.frontend_base_url != f"https://{host}" or "." not in host
                    or len("workspace." + host) > 253 or host.rsplit(".", 1)[1].isdigit()
                    or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                           for label in host.split("."))):
                raise ValueError("Split hosts require FRONTEND_BASE_URL to be a bare HTTPS domain")
            if not self.refresh_cookie_secure:
                raise ValueError("Split hosts require secure refresh cookies")
        return self

    def _app_url(self, subdomain: str) -> str:
        if self.radar_host_mode == "single":
            return self.frontend_base_url
        return f"https://{subdomain}.{urlsplit(self.frontend_base_url).hostname}"

    @property
    def workspace_base_url(self) -> str:
        return self._app_url("workspace")

    @property
    def admin_base_url(self) -> str:
        return self._app_url("admin")

    jwt_secret: str = "development-only-secret-change-me"
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "scientific-research-radar"
    jwt_audience: str = "scientific-research-radar-web"
    access_token_minutes: int = Field(default=15, ge=1, le=1440)
    session_absolute_days: int = Field(default=30, ge=1, le=90)
    refresh_race_grace_seconds: int = Field(default=10, ge=1, le=30)
    radar_runs_per_hour: int = Field(default=5, ge=1, le=100)
    radar_runs_per_day: int = Field(default=20, ge=1, le=1000)
    refresh_token_days: int = Field(default=7, ge=1, le=90)

    refresh_cookie_name: str = "research_radar_refresh"
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    openai_admin_api_key: SecretStr | None = None
    openai_costs_project_id: str | None = Field(default=None, min_length=1, max_length=200)
    stripe_mode: Literal["sandbox", "live"] = "sandbox"
    stripe_api_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_portal_configuration_id: str | None = None
    stripe_checkout_enabled: bool | None = None
    # Compatibility with existing deployments. Never used in live mode.
    stripe_sandbox_api_key: SecretStr | None = None
    subscription_grace_days: int = Field(default=3, ge=0, le=14)
    subscription_sync_max_age_seconds: int = Field(default=86400, ge=900, le=172800)
    stripe_sync_poll_seconds: int = Field(default=5, ge=1, le=60)
    stripe_sync_reconcile_seconds: int = Field(default=900, ge=60, le=86400)
    stripe_sync_max_failures: int = Field(default=8, ge=1, le=20)
    stripe_sandbox_checkout_enabled: bool = False
    stripe_sandbox_webhook_secret: SecretStr | None = None
    stripe_sandbox_portal_configuration_id: str | None = None
    openai_api_key: SecretStr | None = None
    openai_radar_model: str = Field(default="gpt-6-astra", min_length=1, max_length=100)
    openai_radar_discovery_reasoning_effort: Literal["low", "medium", "high", "xhigh"] = "medium"
    openai_radar_summary_reasoning_effort: Literal["low", "medium", "high", "xhigh"] = "low"
    openai_radar_trend_reasoning_effort: Literal["low", "medium", "high", "xhigh"] = "medium"
    openai_radar_briefing_reasoning_effort: Literal["low", "medium", "high", "xhigh"] = "low"
    openai_request_timeout_seconds: float = Field(default=60, ge=15, le=300)
    openai_background_poll_timeout_seconds: float = Field(default=900, ge=60, le=3600)
    openai_background_poll_interval_seconds: float = Field(default=2, ge=0.5, le=10)
    openai_radar_max_output_tokens: int = Field(default=30000, ge=1000, le=128000)
    openai_radar_max_search_tool_calls: int = Field(default=8, ge=1, le=20)
    openai_radar_search_context_size: Literal["low", "medium", "high"] = "medium"
    openai_radar_summary_batch_size: int = Field(default=5, ge=1, le=10)
    radar_history_runs: int = Field(default=3, ge=0, le=20)
    radar_worker_poll_interval_seconds: float = Field(default=1, ge=0.2, le=30)
    radar_worker_lease_seconds: int = Field(default=120, ge=30, le=600)

    super_admin_email: EmailStr = "admin@example.com"
    super_admin_full_name: str = Field(default="System Administrator", min_length=2, max_length=120)
    super_admin_password: str = Field(default="change-me-before-production", min_length=12, max_length=128)

    @property
    def stripe_livemode(self) -> bool:
        return self.stripe_mode == "live"

    @property
    def effective_stripe_api_key(self) -> SecretStr | None:
        return self.stripe_api_key or (self.stripe_sandbox_api_key if not self.stripe_livemode else None)

    @property
    def effective_stripe_webhook_secret(self) -> SecretStr | None:
        return self.stripe_webhook_secret or (self.stripe_sandbox_webhook_secret if not self.stripe_livemode else None)

    @property
    def effective_stripe_portal_configuration_id(self) -> str | None:
        return self.stripe_portal_configuration_id or (self.stripe_sandbox_portal_configuration_id if not self.stripe_livemode else None)

    @property
    def effective_stripe_checkout_enabled(self) -> bool:
        if self.stripe_checkout_enabled is not None:
            return self.stripe_checkout_enabled
        return self.stripe_sandbox_checkout_enabled if not self.stripe_livemode else False

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        key = self.effective_stripe_api_key
        if key and not key.get_secret_value().startswith(("sk_live_", "rk_live_") if self.stripe_livemode else ("sk_test_", "rk_test_")):
            raise ValueError("Stripe API key does not match STRIPE_MODE")
        if self.stripe_livemode and self.effective_stripe_checkout_enabled:
            if not key or not self.effective_stripe_webhook_secret:
                raise ValueError("Live checkout requires STRIPE_API_KEY and STRIPE_WEBHOOK_SECRET")
            if not self.frontend_base_url.startswith("https://"):
                raise ValueError("Live checkout requires an HTTPS FRONTEND_BASE_URL")
        if self.refresh_cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError("SameSite=None refresh cookies must also be Secure")
        if self.environment == "production":
            if len(self.jwt_secret) < 48 or "change-me" in self.jwt_secret:
                raise ValueError("JWT_SECRET must be a long random value in production")
            if not self.refresh_cookie_secure:
                raise ValueError("REFRESH_COOKIE_SECURE must be true in production")
            if len(self.super_admin_password) < 16 or "change-me" in self.super_admin_password.lower():
                raise ValueError("SUPER_ADMIN_PASSWORD must be a strong, non-default value in production")
        if self.radar_worker_lease_seconds < self.openai_request_timeout_seconds + 15:
            raise ValueError(
                "RADAR_WORKER_LEASE_SECONDS must be at least 15 seconds longer "
                "than OPENAI_REQUEST_TIMEOUT_SECONDS"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
