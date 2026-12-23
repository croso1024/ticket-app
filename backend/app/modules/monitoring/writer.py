"""將每秒指標寫入資料庫。每個 API 程序寫入自己的部分，查詢時再合併，不經過 worker（M10）。"""

import json
from collections import deque
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.core.database import Database, query_deadline
from app.modules.monitoring.collector import RETAINED_SECONDS, MetricsCollector, SecondMetrics
from app.runtime import Runtime
from app.worker.runner import WorkerTask

TASK_NAME = "write_metrics"

# 每秒寫入一次。檢查得更頻繁，一秒結束後才能盡快寫入；沒有新的秒數時不會存取資料庫
CHECK_INTERVAL_SECONDS = 0.2
# 資料庫沒有回應時，不可讓告警的檢查一直等待唯一的一條連線
QUERY_TIMEOUT_SECONDS = 2.0

# 兩張表在同一個敘述寫入。重試時略過已寫入的秒數：內容在第一次寫入前就已固定，不會漏掉後來的請求
WRITE_SECONDS = """
    WITH batch AS (
        SELECT * FROM jsonb_to_recordset(CAST(:seconds AS jsonb)) AS item (
            second timestamptz, request_count integer, error_count integer,
            latency_buckets integer[], connection_count integer, orders jsonb
        )
    ), written AS (
        INSERT INTO metric_seconds (second, instance_id, request_count, error_count,
                                    latency_buckets, connection_count)
        SELECT second, :instance_id, request_count, error_count, latency_buckets, connection_count
        FROM batch
        ON CONFLICT (second, instance_id) DO NOTHING
    )
    INSERT INTO order_metric_seconds (second, instance_id, event_id, created_count,
                                      unavailable_count)
    SELECT second, :instance_id, event_id, created_count, unavailable_count
    FROM batch, jsonb_to_recordset(orders) AS item (
        event_id bigint, created_count integer, unavailable_count integer
    )
    ON CONFLICT (second, instance_id, event_id) DO NOTHING
"""


class MetricsWriter:
    def __init__(
        self,
        db: Database,
        collector: MetricsCollector,
        *,
        instance_id: str,
        count_connections: Callable[[], int],
    ) -> None:
        """`db` 必須是專用的連線，避免搶票的尖峰時排不到連線。"""
        self._db = db
        self._collector = collector
        self._instance_id = instance_id
        self._count_connections = count_connections
        # 尚未確認寫入成功的秒數
        self._pending: deque[dict[str, Any]] = deque(maxlen=RETAINED_SECONDS)

    def tasks(self) -> Sequence[WorkerTask]:
        return (WorkerTask(TASK_NAME, CHECK_INTERVAL_SECONDS, self._write_finished),)

    async def write_remaining(self) -> None:
        """寫入包含目前這一秒的所有數據。只能在停止服務、背景工作已結束之後呼叫。"""
        self._collect(include_current=True)
        await self._write_pending()

    async def _write_finished(self, _: Runtime) -> bool:
        self._collect()
        await self._write_pending()
        return False

    def _collect(self, *, include_current: bool = False) -> None:
        finished = self._collector.take_finished(include_current=include_current)
        if finished:
            connections = self._count_connections()
            self._pending.extend(_to_row(second, connections) for second in finished)

    async def _write_pending(self) -> None:
        if not self._pending:
            return
        async with query_deadline(QUERY_TIMEOUT_SECONDS), self._db.autocommit() as connection:
            await connection.execute(
                text(WRITE_SECONDS),
                {"seconds": json.dumps(list(self._pending)), "instance_id": self._instance_id},
            )
        # 失敗時保留，下次連同新的秒數一起寫入
        self._pending.clear()


def _to_row(metrics: SecondMetrics, connection_count: int) -> dict[str, Any]:
    return {
        "second": datetime.fromtimestamp(metrics.second, UTC).isoformat(),
        "request_count": metrics.request_count,
        "error_count": metrics.error_count,
        "latency_buckets": metrics.latency_buckets,
        "connection_count": connection_count,
        "orders": [
            {
                "event_id": event_id,
                "created_count": counts.created,
                "unavailable_count": counts.unavailable,
            }
            for event_id, counts in metrics.orders.items()
        ],
    }
