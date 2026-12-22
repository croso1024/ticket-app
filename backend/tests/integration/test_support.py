"""測試的支援函式本身是否有效。"""

import asyncio

import asyncpg

from tests.support.database import wait_until_blocked


async def test_wait_until_blocked_sees_connections_opened_later(database_url, sql):
    """在 transaction 內等待時，也必須看得到之後才建立的連線，否則會一直等到逾時。"""

    async def lock_from_a_new_connection() -> None:
        connection = await asyncpg.connect(database_url)
        try:
            await connection.execute("SELECT pg_advisory_lock(1)")
        finally:
            await connection.close()

    async with sql.transaction():
        await sql.execute("SELECT pg_advisory_xact_lock(1)")
        # 讓 PostgreSQL 先記下目前的連線
        await sql.fetchval("SELECT count(*) FROM pg_stat_activity")
        waiting = asyncio.create_task(lock_from_a_new_connection())
        async with asyncio.timeout(3):
            await wait_until_blocked(sql)
    await waiting
