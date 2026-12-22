import asyncio
import os
from collections.abc import AsyncIterator

import asyncpg
import pytest

from app.tools.consistency import CHECKS
from tests.support.api import RunningApi, make_settings, running_api
from tests.support.database import check_is_test_database, recreate_database, truncate_all


@pytest.fixture(scope="session")
def prepared_database() -> str:
    """整次測試只重建一次資料庫並執行 migration。"""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("整合測試需要設定 TEST_DATABASE_URL，執行方式見 README.md「執行測試」")
    check_is_test_database(url)
    asyncio.run(recreate_database(url))
    return url


@pytest.fixture
async def database_url(prepared_database: str) -> str:
    """內容已清空的測試資料庫。"""
    connection = await asyncpg.connect(prepared_database)
    try:
        await truncate_all(connection)
    finally:
        await connection.close()
    return prepared_database


@pytest.fixture
async def sql(database_url: str) -> AsyncIterator[asyncpg.Connection]:
    """直接檢查或修改資料庫的連線，每個敘述立即提交。"""
    connection = await asyncpg.connect(database_url)
    try:
        yield connection
    finally:
        await connection.close()


@pytest.fixture
async def api(database_url: str) -> AsyncIterator[RunningApi]:
    async with running_api(make_settings(database_url)) as running:
        yield running


@pytest.fixture
async def consistent_data(database_url: str) -> AsyncIterator[None]:
    """測試結束後，座位、訂單、額度、付款與座位事件必須互相一致。"""
    yield
    connection = await asyncpg.connect(database_url)
    try:
        for name, query in CHECKS.items():
            assert [dict(row) for row in await connection.fetch(query)] == [], name
    finally:
        await connection.close()
