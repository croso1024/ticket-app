"""查詢每秒指標：合併所有副本，並補上沒有資料的秒數。"""

from collections.abc import Sequence

from sqlalchemy import Row, text

from app.core.config import ApiSettings
from app.core.database import Database, query_deadline
from app.core.shared_reads import SharedReads
from app.modules.monitoring.latency import percentile_ms
from app.modules.monitoring.models import Latency, MetricList, MetricPoint, MetricThresholds
from app.modules.monitoring.writer import QUERY_TIMEOUT_SECONDS

MAX_WINDOW_SECONDS = 900

# 最近的兩秒可能還有副本尚未寫入，因此不列出，否則圖表的最後一點會先偏低再跳高。
# 各副本每個延遲區間的次數相加後才計算百分位數，由資料庫相加以減少 API 的 CPU
SELECT_SECONDS = """
    WITH selected AS MATERIALIZED (
        SELECT * FROM metric_seconds
        WHERE second > date_trunc('second', now()) - make_interval(secs => 2 + :window_seconds)
          AND second <= date_trunc('second', now()) - interval '2 seconds'
    ), totals AS (
        SELECT second, sum(request_count) AS requests, sum(error_count) AS errors,
               sum(connection_count) AS connections
        FROM selected GROUP BY second
    ), latency AS (
        SELECT second, array_agg(bucket ORDER BY bucket) AS buckets,
               array_agg(count ORDER BY bucket) AS counts
        FROM (
            SELECT second, position - 1 AS bucket, sum(count) AS count
            FROM selected, unnest(latency_buckets) WITH ORDINALITY AS item (count, position)
            WHERE count > 0
            GROUP BY second, position
        ) AS merged
        GROUP BY second
    ), orders AS (
        SELECT second, sum(created_count) AS created, sum(unavailable_count) AS unavailable
        FROM order_metric_seconds
        WHERE second > date_trunc('second', now()) - make_interval(secs => 2 + :window_seconds)
          AND second <= date_trunc('second', now()) - interval '2 seconds'
        GROUP BY second
    )
    SELECT series.second, totals.requests, totals.errors, totals.connections,
           latency.buckets, latency.counts, orders.created, orders.unavailable,
           now() AS server_time
    FROM generate_series(
        date_trunc('second', now()) - make_interval(secs => 1 + :window_seconds),
        date_trunc('second', now()) - interval '2 seconds',
        interval '1 second'
    ) AS series (second)
    LEFT JOIN totals USING (second)
    LEFT JOIN latency USING (second)
    LEFT JOIN orders USING (second)
    ORDER BY series.second
"""


class MetricsReader:
    def __init__(self, db: Database, settings: ApiSettings) -> None:
        """`db` 為監控專用的連線，查詢不與搶票爭用連線。

        登入的檢查仍使用共用的連線池，因此連線池占滿時端點會回覆 503，但指標與告警照常寫入。
        """
        self._db = db
        self._thresholds = MetricThresholds(
            error_rate=settings.alert_error_rate_percent / 100,
            p95_ms=settings.alert_latency_ms,
            purchase_failure_rate=settings.alert_purchase_failure_rate_percent / 100,
        )
        # 每個開啟監控頁的人每秒查詢一次，同時到達的共用一次讀取
        self._reads = SharedReads(self._read)

    async def list_seconds(self, window_seconds: int) -> MetricList:
        return await self._reads.get(window_seconds)

    async def _read(self, window_seconds: int) -> MetricList:
        async with query_deadline(QUERY_TIMEOUT_SECONDS), self._db.autocommit() as connection:
            result = await connection.execute(
                text(SELECT_SECONDS), {"window_seconds": window_seconds}
            )
            rows = result.all()
        return MetricList(
            items=[_to_point(row) for row in rows],
            next_cursor=None,
            server_time=rows[0].server_time,
            thresholds=self._thresholds,
        )


def ratio(count: int | None, total: int | None) -> float | None:
    """沒有任何次數時沒有比率，而不是 0。"""
    return round(count / total, 6) if count is not None and total else None


def _to_point(row: Row) -> MetricPoint:
    return MetricPoint(
        at=row.second,
        rps=row.requests,
        error_rate=ratio(row.errors, row.requests),
        latency_ms=_latency(row.buckets, row.counts) if row.buckets else None,
        connections=row.connections,
        purchase_failure_rate=ratio(row.unavailable, (row.created or 0) + (row.unavailable or 0)),
    )


def _latency(indexes: Sequence[int], counts: Sequence[int]) -> Latency:
    buckets = list(zip(indexes, counts, strict=True))
    values = [percentile_ms(buckets, percent) for percent in (50, 95, 99)]
    p50, p95, p99 = (round(value) for value in values if value is not None)
    return Latency(p50=p50, p95=p95, p99=p99)
