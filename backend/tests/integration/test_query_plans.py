"""每次下單或輪詢都會執行的查詢，成本不可隨座位數或訂單數增加。

開賣後的一分鐘內，PostgreSQL 通常還沒更新統計資料，會依開賣前的內容選擇索引。因此這裡都是先寫入
開賣前的資料並更新統計，再寫入大量資料，並以實際讀取的 block 數判斷，而不是只確認索引存在。

更新統計之前，資料表必須已有資料：對空的資料表執行 ANALYZE 會保留先前的統計，結果因之前的測試而異。
"""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.admin import logs as admin_logs
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.events import queries as event_queries
from app.modules.events.queries import EventFilters
from app.modules.monitoring import metrics, rules
from app.modules.monitoring.alerts import build_list_query
from app.modules.orders import expiry, queries, seats, state
from app.modules.payments import jobs
from app.modules.realtime import numbering, seat_maps
from app.modules.reports import jobs as export_jobs
from app.modules.reports import service as export_service
from app.modules.seat_import import active
from app.modules.seat_import import jobs as import_jobs
from tests.support.accounts import sign_in
from tests.support.events import create_draft
from tests.support.worker import running_worker

ROWS = 5000
# 其中在更新統計之前就已寫入的筆數
EARLIER_ROWS = 1000
# 走對索引時最多約 20 個 block，讀過所有資料則是 70 個以上
MAX_BLOCKS = 30


async def blocks_read(api, query: str, parameters: dict[str, Any]) -> int:
    """執行多次並取最少的一次。

    先執行的會清除索引中剛失效的項目，正式執行時由持續湧入的請求分攤，因此不計入。API 的背景工作
    正在查詢時無法清除，且同一個 transaction 內不會重新確認，因此每次都使用新的 transaction。
    計畫錯誤時，每一次都會讀過所有資料。
    """
    statement = text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query}")
    blocks = []
    for _ in range(4):
        async with api.runtime.db.transaction() as connection:
            [plan] = (await connection.execute(statement, parameters)).scalar_one()
        blocks.append(plan["Plan"]["Shared Hit Blocks"] + plan["Plan"]["Shared Read Blocks"])
        await asyncio.sleep(0.02)
    return min(blocks)


async def add_seats(sql, event: dict[str, Any], count: int) -> None:
    await sql.execute(
        """
        INSERT INTO seats (event_id, zone_id, row_label, seat_number)
        SELECT event_id, id, 'x', number FROM event_zones, generate_series(1, $2::int) AS number
        WHERE event_id = $1 AND zone_code = 'A'
        """,
        event["id"],
        count,
    )


async def add_orders(sql, event: dict[str, Any], user_ids: list[int], status: str) -> None:
    """每位使用者輪流各一筆，共 ROWS 筆。只供查詢計畫使用，沒有明細。"""
    await sql.execute(
        """
        INSERT INTO orders (event_id, user_id, status, subtotal, service_fee, total,
                            hold_expires_at, request_id, created_at)
        SELECT $1, ($2::bigint[])[1 + number % cardinality($2::bigint[])], $3, 0, 0, 0,
               now() + interval '5 minutes', 'req', now()
        FROM generate_series(1, $4::int) AS number
        """,
        event["id"],
        user_ids,
        status,
        ROWS,
    )


@pytest.fixture
async def owner(api):
    return await sign_in(api)


async def test_allocation_after_the_zone_sold_out(api, sql, owner):
    """整場只有一個區域，統計停留在全部可購買時，最容易選錯索引。"""
    event = await create_draft(api, owner)
    await add_seats(sql, event, ROWS)
    await sql.execute("VACUUM ANALYZE seats")
    await sql.execute("ALTER TABLE seats DROP CONSTRAINT seats_order_id_fkey")
    try:
        await sql.execute("UPDATE seats SET status = 'sold', order_id = 1")
        zone_id = await sql.fetchval("SELECT min(zone_id) FROM seats")
        parameters = {"zone_id": zone_id, "quantity": 2}
        assert await blocks_read(api, seats.PICK_IN_ZONE, parameters) <= MAX_BLOCKS
    finally:
        await sql.execute("TRUNCATE seats CASCADE")
        await sql.execute(
            "ALTER TABLE seats ADD CONSTRAINT seats_order_id_fkey"
            " FOREIGN KEY (order_id) REFERENCES orders (id)"
        )


async def test_specified_seats_of_a_newly_imported_event(api, sql, owner):
    await add_seats(sql, await create_draft(api, owner), ROWS)
    await sql.execute("VACUUM ANALYZE seats")
    await add_seats(sql, await create_draft(api, owner), ROWS)
    seat_ids = [
        row["id"] for row in await sql.fetch("SELECT id FROM seats ORDER BY id DESC LIMIT 4")
    ]
    assert await blocks_read(api, seats.FIND_SPECIFIED, {"seat_ids": seat_ids}) <= MAX_BLOCKS


@pytest.fixture
async def rush(api, sql, owner) -> dict[str, Any]:
    """已有一場結束且付款都已完成的活動，統計更新後，新的活動湧入大量未付款的訂單。"""
    rows = await sql.fetch("""
        INSERT INTO users (email, password_hash, role)
        SELECT number || '@example.com', 'unused', 'user' FROM generate_series(1, 2500) AS number
        RETURNING id
    """)
    user_ids = [row["id"] for row in rows]
    await add_orders(sql, await create_draft(api, owner), user_ids, "paid")
    await sql.execute("""
        INSERT INTO payments (order_id, amount, status, request_id, succeeded_at)
        SELECT id, total, 'succeeded', 'req', now() - interval '1 hour' FROM orders
    """)
    await sql.execute("VACUUM ANALYZE orders, payments")
    event = await create_draft(api, owner)
    await add_orders(sql, event, user_ids, "pending_payment")
    return {"user_id": user_ids[0], "event_id": event["id"]}


async def test_overdue_orders_of_the_buyer(api, rush):
    """每次下單都會執行，不可讀過其他人尚未到期的訂單。"""
    assert await blocks_read(api, state.LOCK_OVERDUE, rush) <= MAX_BLOCKS


async def test_order_list_of_the_buyer(api, rush):
    query, parameters = queries.build_list_query(
        **rush, statuses=["pending_payment", "paid"], limit=20, before_id=None
    )
    # 每筆都要取得活動、使用者、明細與付款，因此上限較高
    assert await blocks_read(api, query, parameters) <= 2 * MAX_BLOCKS


@pytest.mark.parametrize(
    ("query", "parameters"),
    [
        (expiry.LIST_OVERDUE, {"limit": 100}),
        (jobs.SELECT_DUE, {"limit": 20, "status": "processing"}),
    ],
)
async def test_polling_does_not_read_items_that_are_not_due(api, sql, rush, query, parameters):
    """訂單的統計停留在開賣前，付款則已更新。

    付款的統計停留在全部都已完成時，會讀過所有處理中的付款，見 DESIGN.md「背景工作的領取與接手」。
    """
    await sql.execute("""
        INSERT INTO payments (order_id, amount, request_id, next_attempt_at)
        SELECT id, total, 'req', now() + interval '10 seconds' FROM orders
        WHERE status = 'pending_payment'
    """)
    await sql.execute("ANALYZE payments")
    assert await blocks_read(api, query, parameters) <= MAX_BLOCKS


@pytest.fixture
async def import_history(sql, owner, api) -> dict[str, Any]:
    """統計更新後又累積大量已結束的匯入，只有最後一個尚未完成。"""
    event = await create_draft(api, owner)
    await _add_finished_imports(sql, event, 1, EARLIER_ROWS)
    await sql.execute("VACUUM ANALYZE import_jobs")
    await _add_finished_imports(sql, event, EARLIER_ROWS + 1, ROWS)
    await sql.execute(
        """
        INSERT INTO import_jobs (event_id, file_name, file_format, content_hash, mode, request_id)
        VALUES ($1, 'a.csv', 'csv', sha256('unfinished'), 'all_or_nothing', 'req')
        """,
        event["id"],
    )
    return event


async def _add_finished_imports(sql, event: dict[str, Any], first: int, last: int) -> None:
    await sql.execute(
        """
        INSERT INTO import_jobs (event_id, file_name, file_format, content_hash, mode, status,
                                 request_id, finished_at)
        SELECT $1, 'a.csv', 'csv', sha256(number::text::bytea), 'all_or_nothing', 'succeeded',
               'req', now()
        FROM generate_series($2::int, $3::int) AS number
        """,
        event["id"],
        first,
        last,
    )


async def test_polling_for_unfinished_imports(api, import_history):
    """每秒執行，不可讀過已結束的匯入。"""
    assert await blocks_read(api, import_jobs.SELECT_UNFINISHED, {}) <= MAX_BLOCKS


async def test_active_import_of_the_event(api, import_history):
    parameters = {"event_id": import_history["id"]}
    assert await blocks_read(api, active.SELECT_ACTIVE, parameters) <= MAX_BLOCKS


@pytest.fixture
async def export_history(sql, owner, api) -> None:
    """統計更新後又累積大量已完成的匯出：只有一個尚未執行，且只有一個過期的檔案還沒清除。"""
    event = await create_draft(api, owner)
    await _add_finished_exports(sql, event, owner, EARLIER_ROWS)
    await sql.execute("VACUUM ANALYZE export_jobs")
    await _add_finished_exports(sql, event, owner, ROWS - EARLIER_ROWS)
    await sql.execute(
        "UPDATE export_jobs SET file_size = 1 WHERE id = (SELECT max(id) FROM export_jobs)"
    )
    await sql.execute(
        """
        INSERT INTO export_jobs (event_id, created_by, timezone, request_id)
        VALUES ($1, $2, 'UTC', 'req')
        """,
        event["id"],
        owner.user.id,
    )


async def _add_finished_exports(sql, event: dict[str, Any], owner, count: int) -> None:
    """已過期，且檔案都已清除。"""
    await sql.execute(
        """
        INSERT INTO export_jobs (event_id, created_by, timezone, status, request_id, finished_at,
                                 expires_at)
        SELECT $1, $2, 'UTC', 'succeeded', 'req', now(), now() - interval '2 hours'
        FROM generate_series(1, $3::int)
        """,
        event["id"],
        owner.user.id,
        count,
    )


@pytest.mark.parametrize("query", [export_jobs.SELECT_UNFINISHED, export_jobs.SELECT_EXPIRED])
async def test_polling_for_exports(api, export_history, query):
    assert await blocks_read(api, query, {}) <= MAX_BLOCKS


async def test_unfinished_exports_of_the_user(api, owner, export_history):
    """每次建立匯出都會執行，且持有該使用者的鎖。"""
    query = export_service.SELECT_UNFINISHED_OF_USER
    assert await blocks_read(api, query, {"user_id": owner.user.id}) <= MAX_BLOCKS


async def test_reading_one_batch_of_orders(api, sql, rush):
    """每批的成本只與該批的筆數有關，否則匯出的時間會隨訂單數的平方增加。"""
    await add_seats(sql, {"id": rush["event_id"]}, ROWS)
    await sql.execute(
        """
        INSERT INTO order_items (order_id, seat_id, price)
        SELECT numbered.id, seats.id, 0
        FROM (
            SELECT id, row_number() OVER (ORDER BY id) AS number FROM orders WHERE event_id = $1
        ) AS numbered
        JOIN seats ON seats.event_id = $1 AND seats.seat_number = numbered.number
        """,
        rush["event_id"],
    )
    after_id = await sql.fetchval("SELECT max(id) - 1000 FROM orders")
    parameters = {"event_id": rush["event_id"], "after_id": after_id, "last_id": 2**62}
    small, large = [
        await blocks_read(api, export_jobs.SELECT_ORDERS, {**parameters, "limit": limit})
        for limit in (100, 1000)
    ]
    # 每筆約需 10 個 block：買家、明細、座位與付款的索引及資料
    assert small <= 100 * 20
    assert large <= 1000 * 20


async def add_seat_events(sql, event_id: int, count: int, *, numbered: bool) -> None:
    await sql.execute(
        """
        INSERT INTO seat_events (event_id, seq, seat_id, status, seat_version)
        SELECT $1, CASE WHEN $3 THEN number END, number, 'held', 2
        FROM generate_series(1, $2::int) AS number
        """,
        event_id,
        count,
        numbered,
    )


@pytest.fixture
async def seat_event_history(sql) -> int:
    """上一場活動的事件都已編號，統計更新後，新的活動累積大量事件，其中少量尚未編號。"""
    await add_seat_events(sql, 1, ROWS, numbered=True)
    await sql.execute("VACUUM ANALYZE seat_events")
    await add_seat_events(sql, 2, ROWS, numbered=True)
    await add_seat_events(sql, 2, 5, numbered=False)
    return 2


async def test_polling_for_events_to_number(api, seat_event_history):
    """每 0.1 秒執行一次，不可讀過已編號的事件。"""
    assert await blocks_read(api, numbering.LIST_PENDING_EVENTS, {}) <= MAX_BLOCKS


async def test_polling_does_not_read_the_whole_backlog(api, sql):
    """worker 停止一段時間後，只列出活動，不可讀過所有積壓的事件。"""
    await add_seat_events(sql, 1, EARLIER_ROWS, numbered=True)
    await sql.execute("VACUUM ANALYZE seat_events")
    for event_id in (2, 3):
        await add_seat_events(sql, event_id, ROWS, numbered=False)
    assert await blocks_read(api, numbering.LIST_PENDING_EVENTS, {}) <= MAX_BLOCKS


async def test_numbering_a_batch(api, sql, seat_event_history):
    """成本只隨這一批的筆數增加，不隨累積的事件增加。"""
    parameters = {"event_id": seat_event_history, "limit": 5}
    # 每筆都要更新資料與三個索引
    assert await blocks_read(api, numbering.NUMBER_BATCH, parameters) <= 3 * MAX_BLOCKS


async def test_seat_status_does_not_read_past_events(api, seat_event_history):
    """開賣後事件持續累積，取得序號的成本不可隨之增加。這場活動沒有座位。"""
    parameters = {"event_id": seat_event_history}
    assert await blocks_read(api, seat_maps.SELECT_STATUS, parameters) <= MAX_BLOCKS


@pytest.fixture
async def many_events(sql, owner):
    """統計更新後才由其他人建立大量活動，自己的活動只有最舊的 3 個。回傳最舊的建立時間。"""
    other_id = await sql.fetchval(
        "INSERT INTO users (email, password_hash, role)"
        " VALUES ('other@example.com', 'unused', 'user') RETURNING id"
    )
    insert = """
        INSERT INTO events (created_by, title, description, category, venue, status,
                            created_at, sale_starts_at, sale_ends_at)
        SELECT $1, '活動', repeat('內容', 50), '演唱會', '範例體育館', 'published',
               now() + (number + $3::int) * interval '1 minute',
               now() + (number + $3::int) * interval '1 minute', now() + interval '1 year'
        FROM generate_series(1, $2::int) AS number
    """
    await sql.execute(insert, owner.user.id, 3, 0)
    await sql.execute("VACUUM ANALYZE events")
    await sql.execute(insert, other_id, ROWS, 3)
    return await sql.fetchval("SELECT min(created_at) FROM events")


@pytest.mark.parametrize("sort", ["-created_at", "created_at", "sale_starts_at", "-sale_starts_at"])
@pytest.mark.parametrize("role", Role)
@pytest.mark.parametrize("page", ["first", "middle"])
async def test_event_list_reads_only_one_page(api, owner, many_events, sort, role, page):
    """後面的頁也不可讀過前面的活動，否則翻得越後面越慢。"""
    middle = (many_events + timedelta(minutes=ROWS // 2), ROWS // 2)
    query, parameters = event_queries.build_list_query(
        User(id=owner.user.id, email=owner.user.email, role=role),
        EventFilters(),
        sort=sort,
        limit=21,
        after=middle if page == "middle" else None,
        server_time=many_events,
    )
    # 每筆都要取得區域，因此上限較高
    assert await blocks_read(api, query, parameters) <= 2 * MAX_BLOCKS


async def test_own_events_among_many_others(api, sql, owner, many_events):
    """活動由人逐一建立，不會在一分鐘內大量增加，因此這裡先更新統計。"""
    await sql.execute("ANALYZE events")
    query, parameters = event_queries.build_list_query(
        owner.user,
        EventFilters(created_by=owner.user.id),
        sort="-created_at",
        limit=21,
        after=None,
        server_time=many_events,
    )
    assert await blocks_read(api, query, parameters) <= MAX_BLOCKS


@pytest.fixture
async def metric_history(sql) -> None:
    """統計更新後又累積一段時間。指標每秒增加且不會自動清除（M6），因此統計不含最近的時間。"""
    recent = ROWS // 5
    await _add_metrics(sql, recent + 1, ROWS)
    await sql.execute("VACUUM ANALYZE metric_seconds, order_metric_seconds")
    await _add_metrics(sql, 1, recent)


async def _add_metrics(sql, newest: int, oldest: int) -> None:
    """`newest` 到 `oldest` 秒前，每秒一筆。"""
    await sql.execute(
        """
        WITH added AS (
            INSERT INTO metric_seconds (second, instance_id, request_count, error_count,
                                        latency_buckets, connection_count, recorded_at)
            SELECT at, 'a', 1, 0, array_fill(1, ARRAY[80]), 0, at
            FROM generate_series($1::int, $2::int) AS ago,
                 LATERAL (SELECT date_trunc('second', now()) - ago * interval '1 second') AS t (at)
            RETURNING second, instance_id
        )
        INSERT INTO order_metric_seconds (second, instance_id, event_id, created_count,
                                          unavailable_count, recorded_at)
        SELECT second, instance_id, 1, 1, 0, second FROM added
        """,
        newest,
        oldest,
    )


async def test_metrics_do_not_read_the_whole_history(sql, database_url, metric_history):
    """監控頁每秒查詢一次，成本只與查詢的區間有關。"""
    # 不啟動 API，否則它也會寫入指標
    async with running_worker(database_url) as runtime:
        parameters = {"window_seconds": 60}
        query = metrics.SELECT_SECONDS
        assert await blocks_read(SimpleNamespace(runtime=runtime), query, parameters) <= MAX_BLOCKS


@pytest.mark.parametrize("query", [rules.COUNT_ERRORS, rules.SUM_LATENCY])
async def test_alert_rules_do_not_read_the_whole_history(sql, database_url, metric_history, query):
    """每個 API 副本每秒執行一次。"""
    async with running_worker(database_url) as runtime:
        assert await blocks_read(SimpleNamespace(runtime=runtime), query, {}) <= MAX_BLOCKS


async def test_contended_events(api, sql, owner, metric_history):
    """不可為了尋找一個可購買的座位，讀過其他活動的所有座位。"""
    await add_seats(sql, await create_draft(api, owner), ROWS)
    await sql.execute("VACUUM ANALYZE seats")
    event = await create_draft(api, owner)
    await add_seats(sql, event, 10)
    await sql.execute(
        """
        INSERT INTO order_metric_seconds (second, instance_id, event_id, created_count,
                                          unavailable_count)
        VALUES (now(), 'b', $1, 0, 100)
        """,
        event["id"],
    )
    parameters = {"min_attempts": 20, "percent": 70}
    assert await blocks_read(api, rules.FIND_CONTENDED_EVENTS, parameters) <= MAX_BLOCKS


async def test_late_payments(api, sql, rush):
    """過去累積大量付款，最近 10 秒只有少數。"""
    await sql.execute("""
        INSERT INTO payments (order_id, amount, status, request_id, succeeded_at,
                              refund_requested_at)
        SELECT id, 0, 'refunded', 'req', now() - CASE WHEN row_number() OVER () <= 5
                   THEN interval '1 second' ELSE interval '1 hour' END, now()
        FROM orders
    """)
    assert await blocks_read(api, rules.COUNT_LATE_PAYMENTS, {}) <= MAX_BLOCKS


async def test_stalled_tasks(api, sql, rush, import_history, export_history, seat_event_history):
    """累積大量資料，且另有大量尚未到期的訂單與付款。"""
    await sql.execute("""
        INSERT INTO payments (order_id, amount, request_id, next_attempt_at)
        SELECT id, 0, 'req', now() FROM orders WHERE status = 'pending_payment'
    """)
    parameters = {"delay": 0, "refund_delay": 0, "payment_query_interval": 10}
    # 一次查詢七張表的狀態
    assert await blocks_read(api, rules.FIND_WAITING, parameters) <= 2 * MAX_BLOCKS


async def test_running_batch_jobs(api, import_history, export_history):
    assert await blocks_read(api, rules.IS_BATCH_RUNNING, {}) <= MAX_BLOCKS


@pytest.mark.parametrize("status", [None, "active", "resolved"])
async def test_alert_list(api, sql, status):
    """監控頁每秒查詢一次，告警不會自動清除。

    告警增加得很慢，統計會隨之更新，因此這裡寫入全部的資料之後才更新統計。
    """
    await sql.execute(
        """
        INSERT INTO alerts (rule, target, value, threshold, started_at, last_triggered_at,
                            resolved_at)
        SELECT 'error_rate', 'system', 1, 1, now(), now(), now() FROM generate_series(1, $1::int)
        """,
        ROWS,
    )
    await sql.execute("VACUUM ANALYZE alerts")
    query, parameters = build_list_query(status=status, limit=21, before_id=None)
    assert await blocks_read(api, query, parameters) <= MAX_BLOCKS


async def test_logs_of_one_request(api, sql):
    """日誌不會自動清除（M6），查詢一個請求不可讀過所有日誌。查詢的是統計更新之後的請求。"""
    await _add_logs(sql, 1, EARLIER_ROWS)
    await sql.execute("VACUUM ANALYZE service_logs")
    await _add_logs(sql, EARLIER_ROWS + 1, ROWS)
    query, parameters = admin_logs.build_list_query(
        request_id=f"req-{ROWS - 1}", limit=101, after=None
    )
    assert await blocks_read(api, query, parameters) <= MAX_BLOCKS


async def _add_logs(sql, first: int, last: int) -> None:
    """每個請求一筆，且都由前一個請求觸發。"""
    await sql.execute(
        """
        INSERT INTO service_logs (logged_at, service, instance_id, request_id, parent_request_id,
                                  level, event)
        SELECT now(), 'api', 'x', 'req-' || number, 'req-' || (number - 1), 'info', 'test'
        FROM generate_series($1::int, $2::int) AS number
        """,
        first,
        last,
    )
