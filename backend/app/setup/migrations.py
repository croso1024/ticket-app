"""執行資料庫 migration。"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection

_ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"

# 任意但固定的編號，避免兩個初始化程序同時執行 migration
_MIGRATION_LOCK_KEY = 7_201_224


async def upgrade_schema(connection: AsyncConnection, revision: str = "head") -> None:
    await connection.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": _MIGRATION_LOCK_KEY}
    )
    await connection.run_sync(_upgrade, revision)


async def downgrade_schema(connection: AsyncConnection, revision: str) -> None:
    await connection.run_sync(_downgrade, revision)


def _upgrade(connection: Connection, revision: str) -> None:
    command.upgrade(_config(connection), revision)


def _downgrade(connection: Connection, revision: str) -> None:
    command.downgrade(_config(connection), revision)


def _config(connection: Connection) -> Config:
    config = Config(_ALEMBIC_INI)
    config.attributes["connection"] = connection
    return config
