"""告警：各規則的門檻、最少次數與時間的基準，以及紀錄的開始與結束。"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import asyncpg
import pytest

from app.modules.auth.roles import Role
from app.modules.monitoring import rules
from tests.support.accounts import sign_in
from tests.support.alerts import (
    add_event,
    add_orders,
    add_payments,
    read_active,
    running_checker,
)
from tests.support.api import error_code, make_settings, running_api
from tests.support.metrics import add_orders as add_order_metrics
from tests.support.metrics import add_second
from tests.support.waiting import wait_until_equal

ERRORS = ("error_rate", "system")
LATENCY = ("latency_p95", "system")
LATE_PAYMENTS = ("late_payment_rate", "system")


@pytest.fixture
async def checker(database_url):
    async with running_checker(database_url) as running:
        yield running


@pytest.fixture
async def now(sql) -> datetime:
    return await sql.fetchval("SELECT now()")


# ---- 系統錯誤率與延遲 ----


@pytest.mark.parametrize(
    ("requests", "errors", "expected"),
    [
        (500, 5, None),  # 剛好 1%，沒有超過
        (499, 5, 0.01002),
        (4, 4, None),  # 全部失敗，但只有 4 筆
        (5, 5, 1.0),
        (100, 0, None),
        (0, 0, None),
    ],
)
async def test_error_rate(checker, sql, now, requests, errors, expected):
    # 平均分給兩個副本，必須相加後才計算
    for index, instance in enumerate("ab"):
        share = [value // 2 + (value % 2 if index else 0) for value in (requests, errors)]
        await add_second(sql, now, instance=instance, durations=[1] * share[0], errors=share[1])
    await checker.check()
    assert await read_active(sql) == ({ERRORS: expected} if expected is not None else {})


@pytest.mark.parametrize(
    ("fast", "slow", "is_firing"),
    [
        (0, 20, True),
        (0, 19, False),  # 請求太少
        (95, 5, False),  # 第 95 個仍是正常的請求
        (94, 6, True),
    ],
)
async def test_latency(checker, sql, now, fast, slow, is_firing):
    # 各副本的 p95 平均後不會超過門檻，或反過來誤判，因此刻意讓慢的請求集中在一個副本
    await add_second(sql, now, instance="a", durations=[10] * fast)
    await add_second(sql, now, instance="b", durations=[3000] * slow)
    await checker.check()
    active = await read_active(sql)
    assert set(active) == ({LATENCY} if is_firing else set())
    assert all(3000 <= value <= 3450 for value in active.values())


async def test_clock_of_a_replica_does_not_matter(checker, sql, now):
    """副本的時鐘慢或快 20 秒時，仍依寫入的時間判斷。必須合併兩個副本，數量才足以觸發。"""
    for instance, offset in (("slow", -20), ("fast", 20)):
        at = now + timedelta(seconds=offset)
        await add_second(sql, at, instance=instance, durations=[5000] * 10, errors=4)
    await checker.check()
    assert set(await read_active(sql)) == {ERRORS, LATENCY}


async def test_only_the_last_ten_seconds_count(checker, sql, now):
    """副本的時間看似是現在，但實際上是 11 秒前寫入的。"""
    past = now - timedelta(seconds=11)
    event_id = await add_event(sql, seats=1)
    await add_second(sql, now, durations=[5000] * 100, errors=100, recorded_at=past)
    await add_order_metrics(sql, now, event_id=event_id, unavailable=100, recorded_at=past)
    orders = await add_orders(sql, event_id, 10, "expired")
    await add_payments(sql, orders, "refunded", succeeded_at=11, refund_requested_at=1)
    await checker.check()
    assert await read_active(sql) == {}


# ---- 購票失敗率 ----


@pytest.mark.parametrize(
    ("created", "unavailable", "expected"),
    [
        (6, 14, None),  # 剛好 70%
        (5, 15, 0.75),
        (0, 19, None),  # 不到 20 次
        (0, 20, 1.0),
    ],
)
async def test_purchase_failure_rate(checker, sql, now, created, unavailable, expected):
    event_id = await add_event(sql, seats=1, title="熱門活動")
    # 其他活動不受影響，也不會被稀釋
    await add_order_metrics(sql, now, event_id=await add_event(sql, seats=1), created=1000)
    await add_order_metrics(sql, now, instance="a", event_id=event_id, created=created)
    await add_order_metrics(sql, now, instance="b", event_id=event_id, unavailable=unavailable)
    await checker.check()
    rows = await sql.fetch("SELECT rule, target, event_id, event_title, value FROM alerts")
    alert = ("purchase_failure_rate", f"event:{event_id}", event_id, "熱門活動", expected)
    assert [tuple(row) for row in rows] == ([alert] if expected is not None else [])


async def test_event_without_available_seats_is_normal(checker, sql, now):
    """售完後的失敗不代表異常（M7）。"""
    event_id = await add_event(sql, seats=2)
    [order_id] = await add_orders(sql, event_id, 1, "paid")
    await sql.execute("UPDATE seats SET status = 'sold', order_id = $1", order_id)
    await add_order_metrics(sql, now, event_id=event_id, unavailable=1000)
    await checker.check()
    assert await read_active(sql) == {}


async def test_deleted_event(checker, sql, now):
    await add_order_metrics(sql, now, event_id=999, unavailable=1000)
    await checker.check()
    assert await read_active(sql) == {}


# ---- 付款太晚 ----


@pytest.mark.parametrize(
    ("late", "in_time", "expected"),
    [
        (4, 0, None),  # 太少
        (5, 45, None),  # 剛好 10%
        (5, 44, 0.102041),
        (5, 0, 1.0),
    ],
)
async def test_late_payments(checker, sql, late, in_time, expected):
    event_id = await add_event(sql)
    expired = await add_orders(sql, event_id, late, "expired")
    # 等待退款與已退款的都要計算
    await add_payments(
        sql, expired[:2], "refund_pending", succeeded_at=1, refund_requested_at=1, next_attempt_at=0
    )
    await add_payments(sql, expired[2:], "refunded", succeeded_at=1, refund_requested_at=1)
    await add_payments(
        sql, await add_orders(sql, event_id, in_time, "paid"), "succeeded", succeeded_at=1
    )
    await checker.check()
    assert await read_active(sql) == ({LATE_PAYMENTS: expected} if expected is not None else {})


async def test_payment_of_a_cancelled_order_is_not_late(checker, sql):
    """付款途中取消訂單也會退款，但不是因為逾時。"""
    orders = await add_orders(sql, await add_event(sql), 10, "cancelled")
    await add_payments(sql, orders, "refunded", succeeded_at=1, refund_requested_at=1)
    await checker.check()
    assert await read_active(sql) == {}


# ---- 背景工作停滯 ----


async def add_overdue_order(sql: asyncpg.Connection, seconds: float) -> None:
    await add_orders(sql, await add_event(sql), 1, "payment_processing", overdue_seconds=seconds)


async def add_unnumbered_event(sql: asyncpg.Connection, seconds: float) -> None:
    # 第一場活動只等待 1 秒，必須繼續檢查後面的活動
    await sql.execute(
        """
        INSERT INTO seat_events (event_id, seat_id, status, seat_version, created_at)
        VALUES (1, 1, 'held', 2, now() - interval '1 second'),
               (2, 2, 'held', 2, now() - make_interval(secs => $1))
        """,
        seconds,
    )


async def add_unresolved_payment(sql: asyncpg.Connection, seconds: float) -> None:
    # 預設在 10 秒後開始查詢。每次領取都會將下次查詢往後延，不可因此視為正常
    orders = await add_orders(sql, await add_event(sql), 1, "expired")
    await add_payments(sql, orders, "processing", created_at=10 + seconds, next_attempt_at=-10)


async def add_pending_refund(sql: asyncpg.Connection, seconds: float) -> None:
    orders = await add_orders(sql, await add_event(sql), 1, "cancelled")
    await add_payments(
        sql, orders, "refund_pending", refund_requested_at=seconds, next_attempt_at=-300
    )


async def add_import(
    sql: asyncpg.Connection, seconds: float, *, finished: bool = False, status: str = "pending"
) -> int:
    """`seconds` 為幾秒前建立。已結束時則為幾秒前結束。"""
    return await sql.fetchval(
        """
        INSERT INTO import_jobs (event_id, file_name, file_format, content_hash, mode, status,
                                 phase, request_id, created_at, finished_at)
        VALUES ($1, 'a.csv', 'csv', sha256('a'), 'all_or_nothing', $2,
                CASE WHEN $2 = 'running' THEN 'writing' END, 'req',
                now() - make_interval(secs => $3) - CASE WHEN $4 THEN interval '1 hour'
                                                         ELSE interval '0' END,
                CASE WHEN $4 THEN now() - make_interval(secs => $3) END)
        RETURNING id
        """,
        await add_event(sql),
        "succeeded" if finished else status,
        seconds,
        finished,
    )


async def add_export(sql: asyncpg.Connection, seconds: float, *, finished: bool = False) -> int:
    return await sql.fetchval(
        """
        INSERT INTO export_jobs (event_id, created_by, timezone, status, request_id, created_at,
                                 finished_at, expires_at)
        SELECT id, created_by, 'UTC', CASE WHEN $3 THEN 'succeeded' ELSE 'pending' END, 'req',
               now() - make_interval(secs => $2) - CASE WHEN $3 THEN interval '1 hour'
                                                        ELSE interval '0' END,
               CASE WHEN $3 THEN now() - make_interval(secs => $2) END,
               CASE WHEN $3 THEN now() END
        FROM events WHERE id = $1 RETURNING id
        """,
        await add_event(sql),
        seconds,
        finished,
    )


@pytest.mark.parametrize(
    ("task", "add"),
    [
        ("release_expired_orders", add_overdue_order),
        ("number_seat_events", add_unnumbered_event),
        ("query_payment_results", add_unresolved_payment),
        ("refund_payments", add_pending_refund),
        ("import_seats", add_import),
        ("export_orders", add_export),
    ],
)
async def test_stalled_task(
    checker, sql, task: str, add: Callable[[asyncpg.Connection, float], Awaitable[object]]
):
    """等待 7 秒時正常，超過門檻時告警，且只針對停滯的工作。"""
    await add(sql, 7)
    await checker.check()
    assert await read_active(sql) == {}
    await sql.execute("TRUNCATE events CASCADE")
    await sql.execute("TRUNCATE seat_events")
    await add(sql, 60)
    await checker.check()
    [(alert, seconds)] = (await read_active(sql)).items()
    assert alert == ("background_stalled", task)
    assert 60 <= seconds < 65


async def test_refund_that_failed_once(checker, sql):
    """退款失敗一次後約 10 秒重試，不可告警（M11）。其他工作的門檻不受影響。"""
    await add_pending_refund(sql, 25)
    await checker.check()
    assert await read_active(sql) == {}
    await add_pending_refund(sql, 32)
    await add_overdue_order(sql, 12)
    await checker.check()
    rows = await sql.fetch("SELECT target, threshold FROM alerts")
    assert {row["target"]: row["threshold"] for row in rows} == {
        "refund_payments": 30,
        "release_expired_orders": 10,
    }


async def test_overdue_order_that_was_processed(checker, sql):
    """已逾時或付款的訂單，期限雖在過去，但不需處理。"""
    event_id = await add_event(sql)
    for status in ("expired", "paid", "cancelled"):
        await add_orders(sql, event_id, 1, status, overdue_seconds=3600)
    await checker.check()
    assert await read_active(sql) == {}


@pytest.mark.parametrize("add_finished", [add_import, add_export])
async def test_batch_jobs_waiting_in_line(checker, sql, add_finished):
    """前一個批次工作剛結束，排在後面的工作從那時開始等待（M11）。"""
    await add_import(sql, 600)
    await add_export(sql, 600)
    await add_finished(sql, 5, finished=True)
    await checker.check()
    assert await read_active(sql) == {}
    for table in ("import_jobs", "export_jobs"):
        await sql.execute(f"UPDATE {table} SET finished_at = finished_at - interval '60 seconds'")
    await checker.check()
    assert set(await read_active(sql)) == {
        ("background_stalled", "import_seats"),
        ("background_stalled", "export_orders"),
    }


@pytest.mark.parametrize(("kind", "add"), [("import", add_import), ("export", add_export)])
async def test_batch_job_that_is_running(checker, sql, kind, add):
    """job 可能執行很久。以鎖判斷是否正在執行，不看狀態：worker 被終止後狀態仍為執行中。"""
    await add_import(sql, 600)
    await add_export(sql, 600)
    job_id = await add(sql, 600)
    async with checker.runtime.db.session_lock(f"{kind}:{job_id}") as lock:
        assert lock is not None
        await checker.check()
        assert await read_active(sql) == {}
    await checker.check()
    assert len(await read_active(sql)) == 2


async def test_running_status_without_a_worker(checker, sql):
    await add_import(sql, 600, status="running")
    # 其他用途的鎖不代表批次工作正在執行
    async with checker.runtime.db.session_lock("number_seat_events:1"):
        await checker.check()
    assert set(await read_active(sql)) == {("background_stalled", "import_seats")}


async def test_stalled_batch_does_not_hide_other_tasks(checker, sql):
    job_id = await add_import(sql, 600)
    await add_overdue_order(sql, 60)
    async with checker.runtime.db.session_lock(f"import:{job_id}"):
        await checker.check()
    assert set(await read_active(sql)) == {("background_stalled", "release_expired_orders")}


# ---- 門檻的設定 ----


async def test_thresholds_follow_the_settings(database_url, sql, now):
    event_id = await add_event(sql, seats=1)
    await add_second(sql, now, durations=[300] * 100, errors=5)
    await add_order_metrics(sql, now, event_id=event_id, created=50, unavailable=50)
    late = await add_orders(sql, event_id, 5, "expired")
    await add_payments(sql, late, "refunded", succeeded_at=1, refund_requested_at=1)
    await add_overdue_order(sql, 60)
    await add_pending_refund(sql, 60)
    loose = {
        "alert_error_rate_percent": 5,
        "alert_latency_ms": 1000,
        "alert_late_payment_rate_percent": 100,
        "alert_background_delay_seconds": 120,
        "alert_refund_delay_seconds": 120,
    }
    async with running_checker(database_url, **loose) as checker:
        await checker.check()
    assert await read_active(sql) == {}

    strict = {
        "alert_error_rate_percent": 4.5,
        "alert_latency_ms": 200,
        "alert_purchase_failure_rate_percent": 49.5,
        "alert_late_payment_rate_percent": 99,
        "alert_background_delay_seconds": 30,
        "alert_refund_delay_seconds": 45,
    }
    async with running_checker(database_url, **strict) as checker:
        await checker.check()
    rows = await sql.fetch("SELECT rule, target, threshold FROM alerts")
    # 記錄當時的門檻，單位與數值相同
    assert {(row["rule"], row["target"]): row["threshold"] for row in rows} == {
        ERRORS: 0.045,
        LATENCY: 200,
        ("purchase_failure_rate", f"event:{event_id}"): 0.495,
        LATE_PAYMENTS: 0.99,
        ("background_stalled", "release_expired_orders"): 30,
        ("background_stalled", "refund_payments"): 45,
    }


# ---- 紀錄的開始與結束 ----


async def pass_time(sql: asyncpg.Connection, seconds: float) -> None:
    """將告警與指標的時間往前移，如同已經過 `seconds` 秒。"""
    interval = timedelta(seconds=seconds)
    await sql.execute(
        """
        UPDATE alerts SET started_at = started_at - $1::interval,
                          last_triggered_at = last_triggered_at - $1::interval,
                          resolved_at = resolved_at - $1::interval
        """,
        interval,
    )
    await sql.execute(
        "UPDATE metric_seconds SET recorded_at = recorded_at - $1::interval", interval
    )


async def test_lifecycle(checker, sql, now):
    """持續觸發時更新同一筆，10 秒未再觸發才結束，再次發生時建立新的一筆（M8）。"""
    await add_second(sql, now, durations=[1] * 10, errors=5)
    await checker.check()
    first = await sql.fetchrow("SELECT * FROM alerts")
    assert first["started_at"] == first["last_triggered_at"]

    await pass_time(sql, 6)
    await add_second(sql, now + timedelta(seconds=1), durations=[1] * 10, errors=10)
    await checker.check()
    [updated] = await sql.fetch("SELECT * FROM alerts")
    assert (updated["id"], updated["value"], updated["resolved_at"]) == (first["id"], 0.75, None)
    assert updated["last_triggered_at"] - updated["started_at"] >= timedelta(seconds=6)

    # 指標已恢復正常，但距離最後一次觸發還不到 10 秒
    await sql.execute("TRUNCATE metric_seconds")
    await pass_time(sql, 7)
    await checker.check()
    assert set(await read_active(sql)) == {ERRORS}

    await pass_time(sql, 4)
    await checker.check()
    [resolved] = await sql.fetch("SELECT * FROM alerts")
    assert resolved["resolved_at"] - resolved["last_triggered_at"] > timedelta(seconds=10)

    await add_second(sql, now, durations=[1] * 10, errors=5)
    await checker.check()
    rows = await sql.fetch("SELECT id, resolved_at IS NULL AS is_active FROM alerts ORDER BY id")
    assert [row["is_active"] for row in rows] == [False, True]


async def test_logs(database_url, sql, now):
    """開始與結束各記錄一次，持續觸發時不重複記錄。"""
    async with running_checker(database_url) as checker:
        await add_second(sql, now, durations=[1] * 10, errors=5)
        for _ in range(3):
            await checker.check()
        await sql.execute("TRUNCATE metric_seconds")
        await pass_time(sql, 11)
        for _ in range(3):
            await checker.check()
    rows = await sql.fetch(
        "SELECT level, event, payload->>'rule' AS rule FROM service_logs"
        " WHERE event LIKE 'alert%' ORDER BY id"
    )
    assert [tuple(row) for row in rows] == [
        ("warning", "alert_started", "error_rate"),
        ("info", "alert_resolved", "error_rate"),
    ]


async def test_rule_that_fails(database_url, sql, now, monkeypatch):
    """一條規則失敗時，其他規則照常檢查；無法判斷的規則不會因此結束告警。"""
    async with running_checker(database_url) as checker:
        await add_second(sql, now, durations=[5000] * 20, errors=5)
        await checker.check()
        assert set(await read_active(sql)) == {ERRORS, LATENCY}

        await sql.execute("TRUNCATE metric_seconds")
        await pass_time(sql, 60)
        monkeypatch.setattr(rules, "COUNT_ERRORS", "SELECT 1 / 0")
        await checker.check()
        assert set(await read_active(sql)) == {ERRORS}
    failures = await sql.fetch(
        "SELECT payload FROM service_logs WHERE event = 'worker_task_failed'"
    )
    assert len(failures) == 1


# ---- API ----


async def add_alerts(sql: asyncpg.Connection, count: int) -> None:
    """編號為奇數的已結束。"""
    await sql.execute(
        """
        INSERT INTO alerts (rule, target, event_id, event_title, value, threshold, started_at,
                            last_triggered_at, resolved_at)
        SELECT 'purchase_failure_rate', 'event:' || number, number, '活動' || number, 0.8, 0.7,
               now(), now(), CASE WHEN number % 2 = 1 THEN now() END
        FROM generate_series(1, $1::int) AS number
        """,
        count,
    )


async def test_list(api, sql):
    admin = (await sign_in(api, Role.ADMIN)).client
    # 對象不存在於任何資料，API 的檢查不會更新它。結束時間設在之後才不會被結束
    await add_alerts(sql, 5)
    await sql.execute("UPDATE alerts SET last_triggered_at = now() + interval '1 hour'")

    async def list_ids(query: str) -> tuple[list[int], str | None]:
        response = await admin.get(f"/admin/alerts?{query}")
        assert response.status_code == 200, response.text
        body = response.json()
        return [item["id"] for item in body["items"]], body["next_cursor"]

    assert await list_ids("") == ([5, 4, 3, 2, 1], None)
    assert await list_ids("status=active") == ([4, 2], None)
    first, cursor = await list_ids("status=resolved&limit=2")
    assert first == [5, 3]
    assert await list_ids(f"status=resolved&limit=2&cursor={cursor}") == ([1], None)

    response = await admin.get(f"/admin/alerts?status=active&cursor={cursor}")
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    response = await admin.get("/admin/alerts?status=unknown")
    assert (response.status_code, error_code(response)) == (422, "validation_failed")


async def test_running_api_reports_alerts(api, sql):
    """API 自行檢查，不需要 worker（M10）。"""
    admin = (await sign_in(api, Role.ADMIN)).client
    await add_overdue_order(sql, 60)

    async def active_alerts() -> list[dict]:
        return (await admin.get("/admin/alerts?status=active")).json()["items"]

    async def has_alerts() -> bool:
        return bool(await active_alerts())

    await wait_until_equal(has_alerts, True)
    [alert] = await active_alerts()
    assert alert.pop("value") >= 60
    times = [alert.pop(name) for name in ("started_at", "last_triggered_at")]
    assert datetime.fromisoformat(times[0]) <= datetime.fromisoformat(times[1])
    assert alert == {
        "id": 1,
        "rule": "background_stalled",
        "target": "release_expired_orders",
        "event": None,
        "threshold": 10,
        "resolved_at": None,
    }


async def test_monitoring_has_its_own_connection(database_url, sql):
    """搶票占用連線池的所有連線時，最需要指標與告警，兩者仍須照常寫入。"""

    async def is_recorded() -> tuple[bool, bool]:
        """（有新的指標，有告警）。"""
        return tuple(
            await sql.fetchrow(
                "SELECT EXISTS (SELECT FROM metric_seconds), EXISTS (SELECT FROM alerts)"
            )
        )

    async with (
        running_api(make_settings(database_url, db_pool_size=1)) as api,
        api.runtime.db.autocommit(),
    ):
        # 只計算連線被占用之後才寫入的部分
        await sql.execute("TRUNCATE metric_seconds, alerts")
        await add_overdue_order(sql, 60)
        await wait_until_equal(is_recorded, (True, True))


async def test_event_of_the_alert(api, sql):
    admin = (await sign_in(api, Role.ADMIN)).client
    await add_alerts(sql, 1)
    [alert] = (await admin.get("/admin/alerts")).json()["items"]
    assert alert["event"] == {"id": 1, "title": "活動1"}
    assert alert["resolved_at"] is not None
