import uuid
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def behind_pooler(url: str) -> bool:
    """Neon's pooled endpoint (PgBouncer in transaction mode) has '-pooler' in its host name."""
    return "-pooler" in (make_url(url).host or "")


def engine_args(url: str) -> tuple[str, dict[str, Any]]:
    """URL and create_async_engine options. Behind PgBouncer the pooler does the pooling, and consecutive
    transactions may run on different server connections, so asyncpg must not cache prepared statements."""
    if not behind_pooler(url):
        return url, {"pool_pre_ping": True}
    pooled = make_url(url).update_query_dict({"prepared_statement_cache_size": "0"})
    return pooled.render_as_string(hide_password=False), {
        "poolclass": NullPool,
        "connect_args": {
            "statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
        },
    }


def init_engine(url: str | None = None) -> AsyncEngine:
    global _engine, _sessionmaker
    target, options = engine_args(url or get_settings().database_url)
    _engine = create_async_engine(target, **options)
    _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    if _sessionmaker is None:
        init_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session
