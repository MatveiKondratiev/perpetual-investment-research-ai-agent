"""Async SQLAlchemy setup for the API projection database."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy import text

from investment_agent.storage.models import Base


class Database:
    def __init__(self, database_url: str) -> None:
        self.engine: AsyncEngine = create_async_engine(database_url, pool_pre_ping=True)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def create_schema(self) -> None:
        """Create the initial local schema.

        The tables are deliberately small and isolated. A migration tool will
        replace this bootstrap once the schema starts changing between builds.
        """

        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            # This small project deliberately avoids a migration framework for
            # the first local iteration, but existing Docker volumes still need
            # the new manifest column after an upgrade.
            await connection.execute(
                text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS materials_json TEXT NOT NULL DEFAULT '[]'")
            )

    async def dispose(self) -> None:
        await self.engine.dispose()

