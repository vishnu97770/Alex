"""Typed settings. Fails fast at startup listing missing variable *names* only."""

import os
from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    pass


def on_vercel() -> bool:
    """Vercel sets VERCEL=1 in its builds and functions."""
    return bool(os.environ.get("VERCEL"))


def asyncpg_url(url: str) -> str:
    """The asyncpg form of a Postgres URL. Neon and Vercel's Neon integration hand out libpq URLs
    (`postgresql://...?sslmode=require&channel_binding=require`), which asyncpg can't read as they are."""
    scheme, sep, rest = url.partition("://")
    if not sep or scheme not in ("postgres", "postgresql", "postgresql+asyncpg"):
        return url  # e.g. sqlite+aiosqlite in tests
    parts = urlsplit("postgresql+asyncpg://" + rest)
    query: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "sslmode":
            query.append(("ssl", value))  # asyncpg's name for it, same values (require, verify-full, ...)
        elif key != "channel_binding":  # a libpq-only option
            query.append((key, value))
    return urlunsplit(parts._replace(query=urlencode(query)))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    internal_api_token: str = Field(min_length=16)
    workspace_cookie_secret: str = Field(min_length=16)
    app_origin: str = "http://localhost:5173"

    # Real user auth (separate secret from the legacy anonymous workspace cookie).
    auth_jwt_secret: str = Field(min_length=16)
    access_token_ttl_seconds: int = 60 * 60 * 24 * 7
    rate_limit_auth: str = "10/minute"
    rate_limit_heartbeat: str = "20/minute"
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""  # default: {APP_ORIGIN}/api/v1/auth/google/callback
    upload_dir: str = "uploads"
    avatar_max_bytes: int = 2 * 1024 * 1024

    livekit_url: str
    livekit_api_key: str
    livekit_api_secret: str
    agent_name: str = "voice-agent"
    token_ttl_seconds: int = 600

    gemini_api_key: str = ""
    gemini_text_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_models: str = "gemini-3.8-flash,gemini-3.5-flash"
    gemini_timeout_seconds: float = 20.0

    transcript_retention_days: int = 90
    rate_limit_public: str = "30/minute"

    feature_outbound_panel: bool = False

    # Phone calls: LiveKit dials out through a Twilio Elastic SIP trunk. Switched off until SIP_OUTBOUND_TRUNK_ID (the
    # LiveKit outbound trunk, "ST_...") is set; `python -m app.scripts.setup_phone_calls` creates the trunk.
    sip_outbound_trunk_id: str = ""
    sip_ringing_timeout_seconds: int = Field(default=40, ge=10, le=120)
    bulk_call_interval_seconds: float = Field(default=5.0, gt=0)  # how often the bulk queue looks for the next call
    summary_webhook_url: str = ""
    summary_webhook_secret: str = ""

    # Hosting. On a server that stays up (Docker, Railway, local) the call-summary safety net and the bulk calling
    # queue run as loops inside the process. On Vercel an instance runs only while it serves requests, so the loops are
    # off: requests that change a call or a bulk run move the queue on, and a schedule calls /internal/cron/tick.
    background_loops: bool = Field(default_factory=lambda: not on_vercel())
    cron_secret: str = ""  # Vercel Schedules send `Authorization: Bearer <CRON_SECRET>`; empty turns the endpoint off
    trust_forwarded_for: bool = Field(default_factory=on_vercel)  # rate limits key on X-Forwarded-For (Vercel sets it)

    @field_validator("database_url")
    @classmethod
    def _asyncpg_database_url(cls, v: str) -> str:
        return asyncpg_url(v)

    @property
    def phone_calls_enabled(self) -> bool:
        return bool(self.sip_outbound_trunk_id.strip())

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def google_redirect(self) -> str:
        return self.google_redirect_uri or f"{self.app_origin.rstrip('/')}/api/v1/auth/google/callback"


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as e:
        missing = sorted({str(err["loc"][0]).upper() for err in e.errors() if err["loc"]})
        raise ConfigError("Invalid or missing configuration variables: " + ", ".join(missing)) from None
