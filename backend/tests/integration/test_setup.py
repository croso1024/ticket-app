"""資料表與金流服務的資料庫帳號。"""

import asyncio
from urllib.parse import urlsplit

import asyncpg
import pytest

from app.core.database import Database
from app.modules.auth.roles import Role
from app.setup.migrations import downgrade_schema, upgrade_schema
from app.setup.payment_log_role import provision_payment_log_role
from app.setup.seed_accounts import TEST_ACCOUNT_EMAILS, ensure_test_accounts
from tests.support.api import make_settings, running_api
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


def migration_database(database_url: str) -> str:
    """名稱取自目前的測試資料庫，同時執行多份測試時才不會互相干擾。"""
    name = urlsplit(database_url).path.strip("/")
    return with_database(database_url, f"migration_{name}")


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
    url = migration_database(database_url)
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


async def test_simultaneous_setups_do_not_conflict(database_url):
    """兩個初始化程序同時對空的資料庫執行 migration，後者必須等待，而不是重複建立資料表。"""
    url = migration_database(database_url)
    await recreate_database(url)
    databases = [Database(url, application_name="tests", pool_size=1) for _ in range(2)]

    async def upgrade(db: Database) -> None:
        async with db.transaction() as connection:
            await upgrade_schema(connection)

    try:
        async with databases[0].transaction() as connection:
            await downgrade_schema(connection, "base")
        # 先建立連線，兩者才會真的同時開始
        await asyncio.gather(*(db.ping() for db in databases))
        await asyncio.gather(*(upgrade(db) for db in databases))
    finally:
        for db in databases:
            await db.close()


async def test_test_accounts_are_created_once(database_url, sql):
    passwords = {role: f"{role}-password" for role in Role}
    db = Database(database_url, application_name="tests", pool_size=1)
    try:
        async with db.transaction() as connection:
            await ensure_test_accounts(connection, passwords)
        # 之後在系統內修改的內容，不會因為重新啟動而還原
        await sql.execute("UPDATE users SET is_active = false WHERE role = 'viewer'")
        async with db.transaction() as connection:
            await ensure_test_accounts(connection, {role: "changed-password" for role in Role})
    finally:
        await db.close()

    rows = await sql.fetch("SELECT email, role, is_active FROM users ORDER BY id")
    assert [tuple(row) for row in rows] == [
        ("admin@example.com", "admin", True),
        ("user@example.com", "user", True),
        ("viewer@example.com", "viewer", False),
    ]
    async with running_api(make_settings(database_url)) as api:
        for role in (Role.ADMIN, Role.USER):
            response = await api.client.post(
                "/auth/login",
                json={"email": TEST_ACCOUNT_EMAILS[role], "password": passwords[role]},
            )
            assert (response.status_code, response.json()["role"]) == (200, role)
