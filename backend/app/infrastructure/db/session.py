from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings
from app.infrastructure.db.base import Base


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    db_url = settings.database_url
    if db_url.startswith("sqlite+aiosqlite:///"):
        file_part = db_url.removeprefix("sqlite+aiosqlite:///")
        if file_part != ":memory:":
            Path(file_part).parent.mkdir(parents=True, exist_ok=True)
    return create_async_engine(db_url, echo=False, future=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "postgresql":
            await conn.execute(
                text(
                    "ALTER TABLE provider_connections "
                    "ALTER COLUMN project_id DROP NOT NULL"
                )
            )


async def get_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
