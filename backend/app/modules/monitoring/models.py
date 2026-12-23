"""監控的資料格式（docs/API.md「監控指標」與「告警」）。"""

from datetime import datetime
from typing import Literal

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


AlertStatus = Literal["active", "resolved"]
AlertRule = Literal[
    "error_rate", "latency_p95", "purchase_failure_rate", "late_payment_rate", "background_stalled"
]


class AlertEvent(BaseModel):
    """觸發當時的活動，之後可能已修改或刪除。"""

    id: int
    title: str


class Alert(BaseModel):
    id: int
    rule: AlertRule
    # 全站為 system，活動為 event:<編號>，背景工作為工作名稱
    target: str
    event: AlertEvent | None
    # 比率為 0～1，延遲為毫秒，背景工作的等待時間為秒
    value: float
    threshold: float
    started_at: datetime
    last_triggered_at: datetime
    resolved_at: datetime | None


class AlertList(BaseModel):
    items: list[Alert]
    next_cursor: str | None
