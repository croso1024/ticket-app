"""檢查座位、訂單、額度、付款與座位事件是否互相一致。正常執行時，任何時刻都不應有任何一項。

    # 等待進行中的訂單與付款結束（最多 60 秒）後檢查
    docker compose exec api python -m app.tools.consistency --wait 60

結果以 JSON 輸出。有任何不符合，或等待後仍有未結束的工作時，結束代碼為 1。
併發測試於每次結束時也使用同一份檢查。
"""

import argparse
import asyncio
import json
import sys
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import Settings
from app.core.database import Database

# 每一項最多列出的資料筆數，另外回報總數
MAX_EXAMPLES = 20
WAIT_INTERVAL_SECONDS = 1.0

# 每個查詢列出不符合的資料，沒有任何一列代表通過
CHECKS = {
    "同一個座位屬於多筆有效的訂單": """
        SELECT order_items.seat_id, array_agg(orders.id ORDER BY orders.id) AS order_ids
        FROM order_items JOIN orders ON orders.id = order_items.order_id
        WHERE orders.status IN ('pending_payment', 'payment_processing', 'paid')
        GROUP BY order_items.seat_id HAVING count(*) > 1
    """,
    "有效訂單的座位不屬於該訂單，或狀態不符": """
        SELECT orders.id AS order_id, orders.status, seats.id AS seat_id,
               seats.status AS seat_status, seats.order_id AS seat_order_id
        FROM orders
        JOIN order_items ON order_items.order_id = orders.id
        JOIN seats ON seats.id = order_items.seat_id
        WHERE orders.status IN ('pending_payment', 'payment_processing', 'paid')
          AND (seats.order_id IS DISTINCT FROM orders.id
               OR seats.status <> CASE orders.status WHEN 'paid' THEN 'sold' ELSE 'held' END)
    """,
    "座位屬於已結束的訂單，或不在該訂單的明細中": """
        SELECT seats.id AS seat_id, seats.status, seats.order_id, orders.status AS order_status
        FROM seats
        JOIN orders ON orders.id = seats.order_id
        LEFT JOIN order_items
            ON order_items.order_id = seats.order_id AND order_items.seat_id = seats.id
        WHERE orders.status IN ('cancelled', 'expired') OR order_items.seat_id IS NULL
    """,
    "已占用張數與有效訂單的張數不同": """
        SELECT user_id, event_id, quota.seat_count, coalesce(owned.seats, 0) AS seats
        FROM purchase_quotas AS quota
        FULL JOIN (
            SELECT orders.user_id, orders.event_id, count(*) AS seats
            FROM orders JOIN order_items ON order_items.order_id = orders.id
            WHERE orders.status IN ('pending_payment', 'payment_processing', 'paid')
            GROUP BY orders.user_id, orders.event_id
        ) AS owned USING (user_id, event_id)
        WHERE coalesce(quota.seat_count, 0) <> coalesce(owned.seats, 0)
    """,
    "訂單的張數或金額不正確": """
        SELECT orders.id AS order_id, orders.subtotal, orders.service_fee,
               count(order_items.seat_id) AS seats, sum(order_items.price) AS price
        FROM orders LEFT JOIN order_items ON order_items.order_id = orders.id
        GROUP BY orders.id
        HAVING count(order_items.seat_id) NOT BETWEEN 1 AND 4
            OR orders.subtotal <> sum(order_items.price)
            OR orders.service_fee <> (orders.subtotal * 5 + 50) / 100
    """,
    "付款的金額與訂單不同": """
        SELECT payments.id AS payment_id, payments.amount, orders.total
        FROM payments JOIN orders ON orders.id = payments.order_id
        WHERE payments.amount <> orders.total
    """,
    "訂單與付款的狀態不符": """
        SELECT orders.id AS order_id, orders.status, payment.processing, payment.succeeded
        FROM orders CROSS JOIN LATERAL (
            SELECT count(*) FILTER (WHERE status = 'processing') AS processing,
                   count(*) FILTER (WHERE status = 'succeeded') AS succeeded
            FROM payments WHERE payments.order_id = orders.id
        ) AS payment
        WHERE payment.succeeded <> CASE orders.status WHEN 'paid' THEN 1 ELSE 0 END
           OR (orders.status = 'payment_processing' AND payment.processing <> 1)
           -- 逾時的訂單可以有仍在確認的付款（B21）
           OR (orders.status IN ('pending_payment', 'paid', 'cancelled')
               AND payment.processing <> 0)
    """,
    "訂單沒有對應的 idempotency key": """
        SELECT orders.id AS order_id
        FROM orders LEFT JOIN idempotency_keys ON idempotency_keys.order_id = orders.id
        WHERE idempotency_keys.order_id IS NULL
    """,
    "座位的變更與座位事件不符": """
        -- 先彙總所有事件再比對。seat_events 沒有 seat_id 的索引，逐一查詢每個座位會非常慢
        WITH event AS (
            SELECT seat_id, count(*) AS count, count(DISTINCT seat_version) AS versions,
                   max(seat_version) AS last_version,
                   (array_agg(status ORDER BY seat_version DESC))[1] AS last_status
            FROM seat_events GROUP BY seat_id
        )
        SELECT seats.id AS seat_id, seats.status, seats.version,
               coalesce(event.count, 0) AS count, event.last_status
        FROM seats LEFT JOIN event ON event.seat_id = seats.id
        -- version 從 1 開始，每次變更加 1 並產生一筆事件
        WHERE coalesce(event.count, 0) <> seats.version - 1
           OR event.versions <> event.count
           OR (event.last_version, event.last_status) <> (seats.version, seats.status)
    """,
    # 客戶端以序號連續判斷有沒有漏掉事件。尚未編號的事件不算
    "座位事件的序號不連續": """
        SELECT event_id, count(seq) AS numbered, min(seq) AS first, max(seq) AS last
        FROM seat_events WHERE seq IS NOT NULL
        GROUP BY event_id HAVING min(seq) <> 1 OR max(seq) <> count(seq)
    """,
    "同一座位的事件，序號與變更的順序不同": """
        SELECT seat_id, seq, seat_version, previous_version FROM (
            -- 尚未編號的事件排在最後
            SELECT seat_id, seq, seat_version,
                   lag(seat_version) OVER (
                       PARTITION BY seat_id ORDER BY seq NULLS LAST, id
                   ) AS previous_version
            FROM seat_events
        ) AS ordered
        WHERE seat_version <> previous_version + 1
    """,
}


async def find_inconsistencies(connection: AsyncConnection) -> dict[str, list[dict]]:
    """回傳不符合的項目與資料，全部符合時為空。

    每一項都是單一查詢，各自使用一致的快照，因此系統運作中也可執行。
    """
    problems = {}
    for name, query in CHECKS.items():
        result = await connection.execute(text(query))
        rows = [dict(row) for row in result.mappings()]
        if rows:
            problems[name] = rows
    return problems


# 逾時釋放、付款查詢、退款與事件編號都完成後，以下皆為 0。
# 未到期的訂單也算，因此預設的 5 分鐘鎖位須等待較久
_UNFINISHED = """
    SELECT
        (SELECT count(*) FROM orders
         WHERE status IN ('pending_payment', 'payment_processing')) AS orders,
        (SELECT count(*) FROM payments
         WHERE status IN ('processing', 'refund_pending')) AS payments,
        (SELECT count(*) FROM seat_events WHERE seq IS NULL) AS seat_events
"""

# 只列出筆數，供確認檢查的對象不是空的
_TOTALS = """
    SELECT 'orders' AS name, status, count(*) FROM orders GROUP BY status
    UNION ALL SELECT 'seats', status, count(*) FROM seats GROUP BY status
    UNION ALL SELECT 'payments', status, count(*) FROM payments GROUP BY status
    ORDER BY name, status
"""


async def _wait_until_finished(db: Database, wait_seconds: float) -> dict[str, int]:
    """等到沒有進行中的訂單、付款與未編號的事件，或超過時間。回傳最後仍未結束的筆數。"""
    deadline = time.monotonic() + wait_seconds
    while True:
        async with db.autocommit() as connection:
            unfinished = dict((await connection.execute(text(_UNFINISHED))).mappings().one())
        if not any(unfinished.values()) or time.monotonic() >= deadline:
            return unfinished
        await asyncio.sleep(WAIT_INTERVAL_SECONDS)


async def check(db: Database, *, wait_seconds: float | None) -> dict[str, Any]:
    """`wait_seconds` 為 None 時立即檢查，不要求所有工作都已結束。"""
    unfinished = await _wait_until_finished(db, wait_seconds or 0)
    async with db.autocommit() as connection:
        problems = await find_inconsistencies(connection)
        totals: dict[str, dict[str, int]] = {}
        for name, status, count in await connection.execute(text(_TOTALS)):
            totals.setdefault(name, {})[status] = count
    return {
        "passed": not problems and (wait_seconds is None or not any(unfinished.values())),
        "checks": len(CHECKS),
        "problems": {
            name: {"count": len(rows), "examples": rows[:MAX_EXAMPLES]}
            for name, rows in problems.items()
        },
        "unfinished": unfinished,
        "totals": totals,
    }


async def run(arguments: argparse.Namespace) -> dict[str, Any]:
    database_url = Settings.load().database_url.get_secret_value()
    db = Database(database_url, application_name="tools", pool_size=1)
    try:
        return await check(db, wait_seconds=arguments.wait)
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.consistency")
    parser.add_argument(
        "--wait",
        type=float,
        metavar="SECONDS",
        help="先等待進行中的訂單、付款、退款與事件編號結束，超過時間仍未結束視為不通過",
    )
    result = asyncio.run(run(parser.parse_args()))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
