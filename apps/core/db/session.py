"""Async SQLAlchemy 2.x engines and session factories (RW + careops_ai_ro RO)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from apps.core.config import get_settings

_rw_engine: AsyncEngine | None = None
_ro_engine: AsyncEngine | None = None
_rw_session_factory: async_sessionmaker[AsyncSession] | None = None
_ro_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_rw_engine() -> AsyncEngine:
    """Return cached read-write AsyncEngine bound to `DATABASE_URL`."""
    global _rw_engine
    if _rw_engine is None:
        settings = get_settings()
        if settings.DATABASE_URL is None:
            raise RuntimeError("DATABASE_URL must be configured in environment or .env")
        _rw_engine = create_async_engine(
            settings.DATABASE_URL.get_secret_value(),
            pool_pre_ping=True,
            future=True,
        )
    return _rw_engine


def get_ro_engine() -> AsyncEngine:
    """Return cached read-only AsyncEngine bound to `DATABASE_RO_URL` (`careops_ai_ro`)."""
    global _ro_engine
    if _ro_engine is None:
        settings = get_settings()
        if settings.DATABASE_RO_URL is None:
            raise RuntimeError("DATABASE_RO_URL must be configured in environment or .env")
        _ro_engine = create_async_engine(
            settings.DATABASE_RO_URL.get_secret_value(),
            pool_pre_ping=True,
            future=True,
        )
    return _ro_engine


def get_rw_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return cached async sessionmaker for read-write control-layer transactions."""
    global _rw_session_factory
    if _rw_session_factory is None:
        _rw_session_factory = async_sessionmaker(
            bind=get_rw_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _rw_session_factory


def get_ro_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return cached async sessionmaker for strictly read-only AI reasoning queries."""
    global _ro_session_factory
    if _ro_session_factory is None:
        _ro_session_factory = async_sessionmaker(
            bind=get_ro_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _ro_session_factory


@asynccontextmanager
async def get_rw_session() -> AsyncIterator[AsyncSession]:
    """Yield a read-write AsyncSession."""
    factory = get_rw_session_factory()
    async with factory() as session:
        yield session


@asynccontextmanager
async def get_ro_session() -> AsyncIterator[AsyncSession]:
    """Yield a read-only AsyncSession bound to the `careops_ai_ro` DB role."""
    factory = get_ro_session_factory()
    async with factory() as session:
        yield session


async def dispose_engines() -> None:
    """Dispose cached async engines and reset session factories."""
    global _rw_engine, _ro_engine, _rw_session_factory, _ro_session_factory
    if _rw_engine is not None:
        await _rw_engine.dispose()
    if _ro_engine is not None:
        await _ro_engine.dispose()
    _rw_engine = None
    _ro_engine = None
    _rw_session_factory = None
    _ro_session_factory = None

