"""訂單相關資料表的限制，以及一致性檢查本身是否有效。"""

import asyncpg
import pytest

from app.tools.consistency import CHECKS, find_inconsistencies
from tests.support.accounts import sign_in
from tests.support.events import create_published

ORDER = """
    INSERT INTO orders (event_id, user_id, status, subtotal, service_fee, total,
                        hold_expires_at, request_id, created_at)
    VALUES ($1, $2, $3, 9600, 480, 10080, now() + interval '5 minutes', 'req', now())
    RETURNING id
"""


@pytest.fixture
async def paid_order(api, sql):
    """直接以 SQL 寫入一筆兩張的已付款訂單，包含所有相關的資料。"""
    owner = await sign_in(api)
    event = await create_published(api, owner, seats=3)
    order_id = await sql.fetchval(ORDER, event["id"], owner.user.id, "paid")
    await sql.execute("""
        INSERT INTO order_items (order_id, seat_id, price)
        SELECT (SELECT max(id) FROM orders), id, 4800 FROM seats WHERE seat_number <= 2
    """)
    for status in ("held", "sold"):
        await sql.execute(
            """
            WITH changed AS (
                UPDATE seats SET status = $2, order_id = $1, version = version + 1
                WHERE seat_number <= 2 RETURNING event_id, id, status, version
            )
            INSERT INTO seat_events (event_id, seat_id, status, seat_version)
            SELECT * FROM changed
            """,
            order_id,
            status,
        )
    await sql.execute("INSERT INTO purchase_quotas SELECT user_id, event_id, 2 FROM orders")
    await sql.execute("""
        INSERT INTO payments (order_id, amount, status, request_id)
        SELECT id, total, 'succeeded', 'req' FROM orders
    """)
    await sql.execute("""
        INSERT INTO idempotency_keys (user_id, key, content_hash, order_id, response)
        SELECT user_id, 'key', sha256('content'), id, '{}' FROM orders
    """)
    return order_id


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        # 有訂單的活動不可刪除（E4）
        ("DELETE FROM events", asyncpg.ForeignKeyViolationError),
        ("UPDATE seats SET order_id = 999 WHERE seat_number = 1", asyncpg.ForeignKeyViolationError),
        ("UPDATE orders SET total = total + 1", asyncpg.CheckViolationError),
        ("UPDATE orders SET status = 'unknown'", asyncpg.CheckViolationError),
        ("UPDATE purchase_quotas SET seat_count = 5", asyncpg.CheckViolationError),
        ("UPDATE purchase_quotas SET seat_count = -1", asyncpg.CheckViolationError),
        # 需要背景工作處理的狀態必須有下次執行的時間，否則永遠不會被領取
        ("UPDATE payments SET status = 'processing'", asyncpg.CheckViolationError),
        (
            "UPDATE payments SET status = 'refund_pending', next_attempt_at = now()",
            asyncpg.CheckViolationError,
        ),
        # 已付款的訂單不可再有一筆處理中的付款
        (
            "INSERT INTO payments (order_id, amount, request_id, next_attempt_at)"
            " SELECT id, total, 'req', now() FROM orders",
            asyncpg.UniqueViolationError,
        ),
        (
            "INSERT INTO idempotency_keys (user_id, key, content_hash, error_code, response)"
            " SELECT user_id, key, content_hash, 'seats_unavailable', '{}' FROM idempotency_keys",
            asyncpg.UniqueViolationError,
        ),
        ("UPDATE idempotency_keys SET error_code = 'x'", asyncpg.CheckViolationError),
    ],
)
async def test_inconsistent_data_is_rejected_by_the_database(paid_order, sql, statement, error):
    with pytest.raises(error):
        await sql.execute(statement)


CORRUPTIONS = {
    "同一個座位屬於多筆有效的訂單": """
        WITH another AS (
            INSERT INTO orders (event_id, user_id, status, subtotal, service_fee, total,
                                hold_expires_at, request_id, created_at)
            SELECT event_id, user_id, status, 4800, 240, 5040, hold_expires_at, 'req', now()
            FROM orders RETURNING id
        )
        INSERT INTO order_items SELECT another.id, seats.id, 4800 FROM another, seats
        WHERE seat_number = 1
    """,
    "有效訂單的座位不屬於該訂單，或狀態不符": "UPDATE seats SET status = 'held' WHERE id = 1",
    "座位屬於已結束的訂單，或不在該訂單的明細中": "UPDATE orders SET status = 'expired'",
    "已占用張數與有效訂單的張數不同": "UPDATE purchase_quotas SET seat_count = 1",
    "訂單的張數或金額不正確": "UPDATE orders SET service_fee = 479, total = 10079",
    "付款的金額與訂單不同": "UPDATE payments SET amount = amount + 1",
    "訂單與付款的狀態不符": "UPDATE payments SET status = 'failed'",
    "訂單沒有對應的 idempotency key": "DELETE FROM idempotency_keys",
    "座位的變更與座位事件不符": "UPDATE seats SET version = version + 1 WHERE seat_number = 3",
    "座位事件的序號不連續": "UPDATE seat_events SET seq = id + 1",
    "同一座位的事件，序號與變更的順序不同": """
        UPDATE seat_events SET seq = reversed.seq
        FROM (
            SELECT id, row_number() OVER (ORDER BY id DESC) AS seq FROM seat_events
        ) AS reversed
        WHERE seat_events.id = reversed.id
    """,
}


def test_every_check_has_a_corruption():
    assert CORRUPTIONS.keys() == CHECKS.keys()


@pytest.mark.parametrize("check", CORRUPTIONS)
async def test_consistency_checks_detect_corrupted_data(api, paid_order, sql, check):
    async def problems() -> set[str]:
        async with api.runtime.db.transaction() as connection:
            return set(await find_inconsistencies(connection))

    assert await problems() == set()
    await sql.execute(CORRUPTIONS[check])
    assert check in await problems()


async def test_deleted_quota_is_detected(api, paid_order, sql):
    """額度的資料列不存在時，也必須視為不符，而不是略過。"""
    await sql.execute("DELETE FROM purchase_quotas")
    async with api.runtime.db.transaction() as connection:
        assert set(await find_inconsistencies(connection)) == {"已占用張數與有效訂單的張數不同"}
