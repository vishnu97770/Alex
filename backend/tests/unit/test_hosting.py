"""Settings and plumbing that let the backend run on Vercel with a Neon database."""

from types import SimpleNamespace

from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from starlette.requests import Request

from app.core import ratelimit
from app.core.config import Settings, asyncpg_url
from app.db.session import behind_pooler, engine_args

# A made-up address shaped like Neon's pooled ones (the real domain is swapped for a reserved .example one).
NEON_HOST = "ep-cool-1234-pooler.ap-southeast-1.aws.neon.example"
FAKE_PASSWORD = "p%40ss"  # percent-encoded "p@ss"
NEON_POOLED = f"postgresql://app_owner:{FAKE_PASSWORD}@{NEON_HOST}/voice?sslmode=require&channel_binding=require"


def test_neon_url_becomes_asyncpg_form() -> None:
    url = make_url(asyncpg_url(NEON_POOLED))
    assert url.drivername == "postgresql+asyncpg"
    assert url.host == NEON_HOST
    assert url.password == "p@ss"  # percent-encoded characters survive
    assert dict(url.query) == {"ssl": "require"}  # channel_binding is libpq-only


def test_other_urls_are_left_alone() -> None:
    assert asyncpg_url("sqlite+aiosqlite:///:memory:") == "sqlite+aiosqlite:///:memory:"
    plain = "postgresql+asyncpg://voice:voice@localhost:5432/voice"
    assert asyncpg_url(plain) == plain
    assert asyncpg_url("postgres://u:p@h/db").startswith("postgresql+asyncpg://u:p@h/db")


def test_settings_normalize_database_url() -> None:
    s = Settings(database_url=NEON_POOLED)
    assert s.database_url.startswith("postgresql+asyncpg://") and "sslmode" not in s.database_url


def test_pooled_endpoint_turns_off_prepared_statement_caches() -> None:
    pooled = asyncpg_url(NEON_POOLED)
    assert behind_pooler(pooled)
    url, options = engine_args(pooled)
    assert make_url(url).query["prepared_statement_cache_size"] == "0"
    assert make_url(url).password == "p@ss"
    assert options["poolclass"] is NullPool
    assert options["connect_args"]["statement_cache_size"] == 0
    names = {options["connect_args"]["prepared_statement_name_func"]() for _ in range(3)}
    assert len(names) == 3  # unique per statement, so two connections never collide on a name


def test_direct_endpoint_keeps_the_normal_pool() -> None:
    direct = asyncpg_url(NEON_POOLED.replace("-pooler", ""))
    assert not behind_pooler(direct)
    assert engine_args(direct) == (direct, {"pool_pre_ping": True})


def test_background_loops_are_off_on_vercel(monkeypatch) -> None:
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("BACKGROUND_LOOPS", raising=False)
    monkeypatch.delenv("TRUST_FORWARDED_FOR", raising=False)
    s = Settings()
    assert s.background_loops and not s.trust_forwarded_for
    monkeypatch.setenv("VERCEL", "1")
    s = Settings()
    assert not s.background_loops and s.trust_forwarded_for
    monkeypatch.setenv("BACKGROUND_LOOPS", "true")  # an explicit setting wins
    assert Settings().background_loops


def _request(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("10.0.0.7", 1234),
    }
    return Request(scope)


def test_rate_limit_key_uses_forwarded_for_only_when_trusted(monkeypatch) -> None:
    req = _request({"X-Forwarded-For": "203.0.113.9, 10.1.1.1"})
    monkeypatch.setattr(ratelimit, "get_settings", lambda: SimpleNamespace(trust_forwarded_for=True))
    assert ratelimit.client_ip(req) == "203.0.113.9"
    assert ratelimit.client_ip(_request({})) == "10.0.0.7"  # header missing: the connection's address
    monkeypatch.setattr(ratelimit, "get_settings", lambda: SimpleNamespace(trust_forwarded_for=False))
    assert ratelimit.client_ip(req) == "10.0.0.7"
