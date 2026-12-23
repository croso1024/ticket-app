"""告警規則（M3、M7、M11、M14）。每條規則找出目前異常的對象，紀錄的開始與結束見 alerts.py。

時間一律以資料庫為準，因此副本的時鐘不準時仍能正確判斷。查詢由每個 API 副本每秒執行，
不可讀過累積的資料（tests/integration/test_query_plans.py）。
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import ApiSettings
from app.modules.monitoring.latency import percentile_ms
from app.modules.monitoring.metrics import ratio
from app.modules.orders import expiry
from app.modules.payments import jobs as payment_jobs
from app.modules.realtime import numbering
from app.modules.reports import jobs as export_jobs
from app.modules.seat_import import jobs as import_jobs

SYSTEM = "system"

# 數量太少時比率沒有意義：流量很低時，一次錯誤或一次慢請求就會超過門檻
MIN_ERRORS = 5
MIN_REQUESTS_FOR_LATENCY = 20
MIN_ORDER_ATTEMPTS = 20
MIN_LATE_PAYMENTS = 5

_RECENT = "now() - interval '10 seconds'"

COUNT_ERRORS = f"""
    SELECT sum(error_count) AS errors, sum(request_count) AS requests
    FROM metric_seconds WHERE recorded_at > {_RECENT}
"""
SUM_LATENCY = f"""
    SELECT position - 1 AS bucket, sum(count) AS count
    FROM metric_seconds, unnest(latency_buckets) WITH ORDINALITY AS item (count, position)
    WHERE recorded_at > {_RECENT} AND count > 0
    GROUP BY position ORDER BY position
"""
# 只有超過門檻的活動才確認是否還有座位。以 LATERAL 逐區尋找，並使用 seats_available_idx
# 的排序，避免 PostgreSQL 改為讀過所有座位
FIND_CONTENDED_EVENTS = f"""
    SELECT events.id, events.title, recent.unavailable, recent.attempts
    FROM (
        SELECT event_id, sum(unavailable_count) AS unavailable,
               sum(created_count + unavailable_count) AS attempts
        FROM order_metric_seconds WHERE recorded_at > {_RECENT}
        GROUP BY event_id
        HAVING sum(created_count + unavailable_count) >= :min_attempts
           AND sum(unavailable_count) * 100
               > sum(created_count + unavailable_count) * CAST(:percent AS double precision)
    ) AS recent
    JOIN events ON events.id = recent.event_id
    CROSS JOIN LATERAL (
        SELECT FROM event_zones
        CROSS JOIN LATERAL (
            SELECT FROM seats
            WHERE seats.zone_id = event_zones.id AND seats.status = 'available'
            ORDER BY seats.id + 0 LIMIT 1
        ) AS seat
        WHERE event_zones.event_id = events.id LIMIT 1
    ) AS available
"""
# 需要退款的付款才讀取訂單。使用子查詢的值而不是 EXISTS，PostgreSQL 才不會改為讀過整張 orders
COUNT_LATE_PAYMENTS = f"""
    SELECT count(*) AS succeeded,
           count(*) FILTER (
               WHERE payments.status <> 'succeeded' AND (
                   SELECT orders.status FROM orders WHERE orders.id = payments.order_id
               ) = 'expired'
           ) AS late
    FROM payments WHERE succeeded_at > {_RECENT}
"""
# 各工作最早一筆待處理項目開始等待的時間（M11）。待編號的事件逐一跳到下一個活動，理由見
# app/modules/realtime/numbering.py。付款與退款不使用 next_attempt_at，每次領取都會往後延
FIND_WAITING = f"""
    WITH RECURSIVE unnumbered AS (
        (
            SELECT event_id, created_at FROM seat_events
            WHERE seq IS NULL ORDER BY event_id, id LIMIT 1
        )
        UNION ALL
        SELECT following.event_id, following.created_at
        FROM unnumbered CROSS JOIN LATERAL (
            SELECT event_id, created_at FROM seat_events
            WHERE seq IS NULL AND event_id > unnumbered.event_id ORDER BY event_id, id LIMIT 1
        ) AS following
    ), batch AS (
        SELECT greatest(
            (SELECT max(finished_at) FROM import_jobs WHERE finished_at IS NOT NULL),
            (SELECT max(finished_at) FROM export_jobs WHERE finished_at IS NOT NULL)
        ) AS finished_at
    ), waiting (task, since) AS (
        (
            SELECT '{expiry.TASK_NAME}', hold_expires_at FROM orders
            WHERE status IN ('pending_payment', 'payment_processing') AND hold_expires_at <= now()
            ORDER BY hold_expires_at LIMIT 1
        )
        UNION ALL
        SELECT '{numbering.TASK_NAME}', min(created_at) FROM unnumbered
        UNION ALL
        (
            SELECT '{payment_jobs.QUERY_TASK_NAME}',
                   created_at + make_interval(secs => :payment_query_interval)
            FROM payments WHERE status = 'processing' ORDER BY created_at LIMIT 1
        )
        UNION ALL
        (
            SELECT '{payment_jobs.REFUND_TASK_NAME}', refund_requested_at
            FROM payments WHERE status = 'refund_pending' ORDER BY refund_requested_at LIMIT 1
        )
        UNION ALL
        (
            SELECT '{import_jobs.TASK_NAME}', greatest(created_at, batch.finished_at)
            FROM import_jobs CROSS JOIN batch
            WHERE status IN ('pending', 'running') ORDER BY id LIMIT 1
        )
        UNION ALL
        (
            SELECT '{export_jobs.TASK_NAME}', greatest(created_at, batch.finished_at)
            FROM export_jobs CROSS JOIN batch
            WHERE status IN ('pending', 'running') ORDER BY id LIMIT 1
        )
    )
    SELECT task, CAST(extract(epoch FROM now() - since) AS double precision) AS seconds, delay
    FROM waiting CROSS JOIN LATERAL (
        SELECT CASE task WHEN '{payment_jobs.REFUND_TASK_NAME}'
                   THEN CAST(:refund_delay AS double precision)
                   ELSE CAST(:delay AS double precision)
               END AS delay
    ) AS threshold
    WHERE since < now() - make_interval(secs => delay)
"""
_BATCH_TASKS = frozenset({import_jobs.TASK_NAME, export_jobs.TASK_NAME})
# 執行中的 job 由 worker 持有鎖（Database.session_lock）。64 位元的鎖編號在 pg_locks 分成兩欄，
# 且 objsubid 為 1
IS_BATCH_RUNNING = """
    SELECT EXISTS (
        SELECT FROM pg_locks
        WHERE locktype = 'advisory' AND granted AND objsubid = 1
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND (CAST(classid AS bigint) << 32 | CAST(objid AS bigint)) IN (
              SELECT hashtextextended('import:' || id, 0) FROM import_jobs
              WHERE status IN ('pending', 'running')
              UNION ALL
              SELECT hashtextextended('export:' || id, 0) FROM export_jobs
              WHERE status IN ('pending', 'running')
          )
    )
"""


@dataclass(frozen=True, slots=True)
class Firing:
    """目前異常的一個對象。`value` 的單位與規則的門檻相同。"""

    target: str
    value: float
    event_id: int | None = None
    event_title: str | None = None
    # 同一規則的對象有不同門檻時使用，未提供時為規則的門檻
    threshold: float | None = None


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    threshold: float
    find: Callable[[AsyncConnection], Awaitable[Sequence[Firing]]]
    # 不屬於任何請求
    request_id: None = None


def create_rules(settings: ApiSettings) -> Sequence[Rule]:
    """比率的門檻為 0～1，延遲為毫秒，等待時間為秒。"""
    error_rate = settings.alert_error_rate_percent / 100
    late_payment_rate = settings.alert_late_payment_rate_percent / 100
    purchase_failure_percent = settings.alert_purchase_failure_rate_percent
    delay = settings.alert_background_delay_seconds
    return (
        Rule("error_rate", error_rate, partial(_find_errors, threshold=error_rate)),
        Rule(
            "latency_p95",
            settings.alert_latency_ms,
            partial(_find_latency, threshold=settings.alert_latency_ms),
        ),
        Rule(
            "purchase_failure_rate",
            purchase_failure_percent / 100,
            partial(_find_contended_events, percent=purchase_failure_percent),
        ),
        Rule(
            "late_payment_rate",
            late_payment_rate,
            partial(_find_late_payments, threshold=late_payment_rate),
        ),
        Rule(
            "background_stalled",
            delay,
            partial(
                _find_stalled_tasks,
                delay=delay,
                refund_delay=settings.alert_refund_delay_seconds,
                payment_query_interval=settings.payment_query_interval_seconds,
            ),
        ),
    )


async def _find_errors(connection: AsyncConnection, *, threshold: float) -> Sequence[Firing]:
    counts = (await connection.execute(text(COUNT_ERRORS))).one()
    rate = ratio(counts.errors, counts.requests)
    if rate is None or rate <= threshold or counts.errors < MIN_ERRORS:
        return []
    return [Firing(SYSTEM, rate)]


async def _find_latency(connection: AsyncConnection, *, threshold: float) -> Sequence[Firing]:
    rows = (await connection.execute(text(SUM_LATENCY))).all()
    buckets = [(row.bucket, row.count) for row in rows]
    p95 = percentile_ms(buckets, 95)
    if p95 is None or p95 <= threshold:
        return []
    if sum(count for _, count in buckets) < MIN_REQUESTS_FOR_LATENCY:
        return []
    return [Firing(SYSTEM, round(p95))]


async def _find_contended_events(
    connection: AsyncConnection, *, percent: float
) -> Sequence[Firing]:
    result = await connection.execute(
        text(FIND_CONTENDED_EVENTS), {"min_attempts": MIN_ORDER_ATTEMPTS, "percent": percent}
    )
    return [
        Firing(
            f"event:{row.id}",
            round(row.unavailable / row.attempts, 6),
            event_id=row.id,
            event_title=row.title,
        )
        for row in result
    ]


async def _find_late_payments(connection: AsyncConnection, *, threshold: float) -> Sequence[Firing]:
    counts = (await connection.execute(text(COUNT_LATE_PAYMENTS))).one()
    rate = ratio(counts.late, counts.succeeded)
    if rate is None or rate <= threshold or counts.late < MIN_LATE_PAYMENTS:
        return []
    return [Firing(SYSTEM, rate)]


async def _find_stalled_tasks(
    connection: AsyncConnection,
    *,
    delay: float,
    refund_delay: float,
    payment_query_interval: float,
) -> Sequence[Firing]:
    result = await connection.execute(
        text(FIND_WAITING),
        {
            "delay": delay,
            "refund_delay": refund_delay,
            "payment_query_interval": payment_query_interval,
        },
    )
    stalled = [Firing(row.task, round(row.seconds, 1), threshold=row.delay) for row in result]
    # 查詢 pg_locks 會短暫鎖住整個鎖表，因此只在有批次工作等待過久時執行
    if any(firing.target in _BATCH_TASKS for firing in stalled) and await connection.scalar(
        text(IS_BATCH_RUNNING)
    ):
        return [firing for firing in stalled if firing.target not in _BATCH_TASKS]
    return stalled
