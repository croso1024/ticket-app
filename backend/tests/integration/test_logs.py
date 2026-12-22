"""批次寫入 service_logs。"""

import asyncio
from datetime import UTC, datetime

import pytest

from app.core.logs import LogRecord, PostgresLogWriter


def record(event: str) -> LogRecord:
    return LogRecord(datetime.now(UTC), "api", "x", None, None, "info", event)


async def test_writing_continues_after_an_interrupted_write(database_url, sql):
    """寫入逾時後，該批不可寫入一半，之後的日誌仍須正常寫入。"""
    writer = PostgresLogWriter(database_url)
    try:
        async with sql.transaction():
            await sql.execute("LOCK TABLE service_logs")
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.2):
                    await writer.write([record("interrupted")])
        await writer.write([record("next")])
    finally:
        await writer.close()
    assert await sql.fetchval("SELECT array_agg(event) FROM service_logs") == ["next"]
