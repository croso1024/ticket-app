"""檢查座位、訂單、額度、付款與座位事件是否互相一致。正常執行時，任何時刻都不應有任何一項。

併發測試於每次結束時呼叫；壓測後的一致性檢查（docs/PLAN.md 第 5 項）也使用同一份。
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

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
        SELECT seats.id AS seat_id, seats.status, seats.version, event.count, event.last_status
        FROM seats CROSS JOIN LATERAL (
            SELECT count(*) AS count, count(DISTINCT seat_version) AS versions,
                   max(seat_version) AS last_version,
                   (array_agg(status ORDER BY seat_version DESC))[1] AS last_status
            FROM seat_events WHERE seat_events.seat_id = seats.id
        ) AS event
        -- version 從 1 開始，每次變更加 1 並產生一筆事件
        WHERE event.count <> seats.version - 1
           OR event.versions <> event.count
           OR (event.count > 0
               AND (event.last_version, event.last_status) <> (seats.version, seats.status))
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
