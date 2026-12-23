"""檢查告警，以及直接寫入會觸發告警的資料。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import asyncpg

from app.modules.monitoring.alerts import AlertChecker
from app.runtime import Runtime
from tests.support.worker import running_worker


@dataclass(frozen=True)
class Checker:
    """獨立執行的告警檢查，如同另一個 API 副本。不啟動 API，因此只在呼叫時檢查。"""

    runtime: Runtime
    alerts: AlertChecker

    async def check(self) -> None:
        await self.alerts.check(self.runtime)


@asynccontextmanager
async def running_checker(database_url: str, **settings: object) -> AsyncIterator[Checker]:
    async with running_worker(database_url, **settings) as runtime:
        yield Checker(runtime, AlertChecker(runtime.db, runtime.settings))


async def read_active(sql: asyncpg.Connection) -> dict[tuple[str, str], float]:
    """進行中的告警：（規則，對象）→ 數值。"""
    rows = await sql.fetch("SELECT rule, target, value FROM alerts WHERE resolved_at IS NULL")
    return {(row["rule"], row["target"]): row["value"] for row in rows}


async def add_event(sql: asyncpg.Connection, *, seats: int = 0, title: str = "活動") -> int:
    """活動有兩個區域，可購買的座位只在第二個。"""
    event_id = await sql.fetchval(
        """
        WITH owner AS (
            INSERT INTO users (email, password_hash, role)
            VALUES (gen_random_uuid() || '@example.com', 'unused', 'user') RETURNING id
        )
        INSERT INTO events (created_by, title, description, category, venue, status,
                            sale_starts_at, sale_ends_at)
        SELECT id, $1, '', '演唱會', '範例體育館', 'published', now(), now() + interval '1 day'
        FROM owner RETURNING id
        """,
        title,
    )
    await sql.execute(
        """
        WITH zones AS (
            INSERT INTO event_zones (event_id, zone_code, price)
            VALUES ($1, 'A', 100), ($1, 'B', 100) RETURNING id, zone_code
        )
        INSERT INTO seats (event_id, zone_id, row_label, seat_number)
        SELECT $1, id, '1', number FROM zones, generate_series(1, $2::int) AS number
        WHERE zone_code = 'B'
        """,
        event_id,
        seats,
    )
    return event_id


async def add_orders(
    sql: asyncpg.Connection, event_id: int, count: int, status: str, *, overdue_seconds: float = 0
) -> list[int]:
    """只供告警的查詢使用，沒有明細。`overdue_seconds` 為超過鎖位期限多久。"""
    rows = await sql.fetch(
        """
        INSERT INTO orders (event_id, user_id, status, subtotal, service_fee, total,
                            hold_expires_at, request_id, created_at)
        SELECT id, created_by, $2, 0, 0, 0, now() - make_interval(secs => $3), 'req', now()
        FROM events, generate_series(1, $4::int) WHERE id = $1
        RETURNING id
        """,
        event_id,
        status,
        overdue_seconds,
        count,
    )
    return [row["id"] for row in rows]


async def add_payments(
    sql: asyncpg.Connection, order_ids: list[int], status: str, **ages: float
) -> None:
    """`ages` 的名稱為時間欄位，值為該時間在幾秒前。負數代表之後。"""
    columns: dict[str, Any] = {name: -age for name, age in ages.items()}
    names = "".join(f", {name}" for name in columns)
    values = "".join(
        f", now() + make_interval(secs => ${position})" for position in range(3, 3 + len(columns))
    )
    await sql.execute(
        f"""
        INSERT INTO payments (order_id, amount, status, request_id{names})
        SELECT order_id, 0, $2, 'req'{values} FROM unnest($1::bigint[]) AS order_id
        """,
        order_ids,
        status,
        *columns.values(),
    )
