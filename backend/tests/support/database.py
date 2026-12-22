"""測試專用的資料庫。"""

import asyncio
from urllib.parse import urlsplit, urlunsplit

import asyncpg

from app.core.database import Database
from app.setup.migrations import upgrade_schema
from app.setup.payment_log_role import provision_payment_log_role

# 帳號屬於整個資料庫伺服器，使用不同的名稱才不會改到同一台伺服器上其他服務的密碼
TEST_LOG_ROLE = "payment_logger_test"
TEST_LOG_PASSWORD = "quote ' and % and :colon"


def check_is_test_database(url: str) -> None:
    """測試會刪除整個資料庫，因此只接受名稱以 _test 結尾的資料庫。"""
    name = _database_name(url)
    if not name.endswith("_test"):
        raise RuntimeError(f"TEST_DATABASE_URL 的資料庫名稱必須以 _test 結尾，目前為 {name}")


async def recreate_database(url: str) -> None:
    check_is_test_database(url)
    name = _database_name(url)
    connection = await asyncpg.connect(with_database(url, "postgres"))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await connection.execute(f'CREATE DATABASE "{name}"')
    finally:
        await connection.close()

    db = Database(url, application_name="tests", pool_size=1)
    try:
        async with db.transaction() as transaction:
            await upgrade_schema(transaction)
            await provision_payment_log_role(transaction, TEST_LOG_PASSWORD, role=TEST_LOG_ROLE)
    finally:
        await db.close()


async def truncate_all(connection: asyncpg.Connection) -> None:
    tables = await connection.fetchval("""
        SELECT string_agg(quote_ident(tablename), ', ')
        FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'
    """)
    await connection.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")


async def wait_until_blocked(connection: asyncpg.Connection, count: int = 1) -> None:
    """等到測試資料庫中有 `count` 個連線正在等待鎖，用來確認操作真的在排隊。"""

    async def blocked() -> int:
        # 在 transaction 內，PostgreSQL 會沿用第一次查詢時的連線清單，看不到之後才建立的連線
        await connection.execute("SELECT pg_stat_clear_snapshot()")
        return await connection.fetchval("""
            SELECT count(*) FROM pg_stat_activity
            WHERE wait_event_type = 'Lock' AND datname = current_database()
        """)

    async with asyncio.timeout(10):
        while await blocked() < count:  # noqa: ASYNC110 - 資料庫的狀態沒有可通知的事件
            await asyncio.sleep(0.01)


def with_database(url: str, name: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{name}"))


def _database_name(url: str) -> str:
    return urlsplit(url).path.strip("/")
