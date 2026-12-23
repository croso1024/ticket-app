"""監控的資料格式（docs/API.md「監控指標」）。"""

from datetime import datetime

from pydantic import BaseModel


class Latency(BaseModel):
    p50: int
    p95: int
    p99: int


class MetricPoint(BaseModel):
    """一秒內所有 API 副本的合計。沒有任何副本的資料時，除了 `at` 以外皆為 null。"""

    at: datetime
    rps: int | None
    # 沒有請求時為 null
    error_rate: float | None
    latency_ms: Latency | None
    connections: int | None
    # 全站合計。沒有下單時為 null
    purchase_failure_rate: float | None


class MetricThresholds(BaseModel):
    error_rate: float
    p95_ms: int
    purchase_failure_rate: float


class MetricList(BaseModel):
    items: list[MetricPoint]
    # 固定回傳整個區間，因此一律為 null
    next_cursor: str | None
    server_time: datetime
    thresholds: MetricThresholds
