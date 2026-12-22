"""資料表與金流服務的資料庫帳號。"""

import asyncpg
import pytest

from app.core.database import Database
from app.setup.migrations import downgrade_schema, upgrade_schema
from app.setup.payment_log_role import provision_payment_log_role
from tests.support.database import (
    TEST_LOG_PASSWORD,
    TEST_LOG_ROLE,
    recreate_database,
    with_database,
)

INSERT_LOG = """
    INSERT INTO service_logs (logged_at, service, instance_id, level, event)
    VALUES (now(), 'payment', 'x', 'info', 'test')
"""


async def connect_as_log_role(database_url: str) -> asyncpg.Connection:
    return await asyncpg.connect(database_url, user=TEST_LOG_ROLE, password=TEST_LOG_PASSWORD)


async def test_payment_log_role_can_insert_logs(database_url, sql):
    connection = await connect_as_log_role(database_url)
    try:
        await connection.execute(INSERT_LOG)
    finally:
        await connection.close()
    assert await sql.fetchval("SELECT count(*) FROM service_logs") == 1


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM service_logs",
        "UPDATE service_logs SET event = 'changed'",
        "DELETE FROM service_logs",
        "TRUNCATE service_logs",
        "CREATE TABLE mine (id int)",
        "CREATE TEMPORARY TABLE mine (id int)",
    ],
)
async def test_payment_log_role_cannot_do_anything_else(database_url, statement):
    connection = await connect_as_log_role(database_url)
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute(statement)
    finally:
        await connection.close()


async def test_payment_log_role_has_no_privilege_on_any_other_table(sql):
    # 直接列出目前所有的資料表，之後新增的資料表會自動納入
    privileges = await sql.fetch(
        """
        SELECT tablename, privilege
        FROM pg_tables,
             unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES',
                          'TRIGGER']) AS privilege
        WHERE schemaname = 'public'
          AND has_table_privilege($1, format('public.%I', tablename), privilege)
        """,
        TEST_LOG_ROLE,
    )
    assert [tuple(row) for row in privileges] == [("service_logs", "INSERT")]


async def test_setup_can_be_repeated_and_updates_password(database_url):
    db = Database(database_url, application_name="tests", pool_size=1)
    try:
        for password in ("changed", TEST_LOG_PASSWORD):
            async with db.transaction() as connection:
                await upgrade_schema(connection)
                await provision_payment_log_role(connection, password, role=TEST_LOG_ROLE)
            connection = await asyncpg.connect(database_url, user=TEST_LOG_ROLE, password=password)
            await connection.close()
    finally:
        await db.close()


async def test_every_migration_can_be_reverted(database_url):
    url = with_database(database_url, "ticket_app_migration_test")
    await recreate_database(url)
    db = Database(url, application_name="tests", pool_size=1)
    try:
        async with db.transaction() as connection:
            await downgrade_schema(connection, "base")
            remaining = await connection.exec_driver_sql(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
            assert remaining.scalars().all() == ["alembic_version"]
            await upgrade_schema(connection)
    finally:
        await db.close()
