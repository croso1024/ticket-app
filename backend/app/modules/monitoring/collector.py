"""在記憶體內累計每秒的請求與下單結果。

每個請求都會經過這裡，因此不可存取資料庫。寫入由 `writer.py` 在背景執行。
"""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from app.modules.monitoring.latency import BUCKET_COUNT, bucket_index

# 資料庫無法使用時最多保留的秒數，更早的捨棄（M5）
RETAINED_SECONDS = 60


@dataclass(slots=True)
class OrderCounts:
    created: int = 0
    unavailable: int = 0


@dataclass(slots=True)
class SecondMetrics:
    """`second` 為本機時間的 Unix 秒數。"""

    second: int
    request_count: int = 0
    error_count: int = 0
    latency_buckets: list[int] = field(default_factory=lambda: [0] * BUCKET_COUNT)
    # 以活動編號為 key，只包含有下單的活動
    orders: dict[int, OrderCounts] = field(default_factory=dict)


class MetricsCollector:
    """只在 event loop 內使用，不需要鎖。

    本機時鐘往回調整時沿用目前的秒數，直到時鐘追上為止：已結束的秒數可能已寫入資料庫，
    再次使用會與既有的資料衝突。
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._current = SecondMetrics(int(clock()))
        self._finished: deque[SecondMetrics] = deque(maxlen=RETAINED_SECONDS)

    def record_request(self, *, is_error: bool, duration_ms: float | None) -> None:
        """`duration_ms` 為 None 時不計入延遲，仍計入請求數與錯誤數。"""
        self._advance()
        self._current.request_count += 1
        self._current.error_count += is_error
        if duration_ms is not None:
            self._current.latency_buckets[bucket_index(duration_ms)] += 1

    def record_order_created(self, event_id: int) -> None:
        self._order_counts(event_id).created += 1

    def record_seats_unavailable(self, event_id: int) -> None:
        self._order_counts(event_id).unavailable += 1

    def take_finished(self, *, include_current: bool = False) -> list[SecondMetrics]:
        """取出已結束的秒數，之後不會再改變。沒有請求的秒數也包含在內。

        `include_current` 只在停止服務時使用，連同尚未結束的一秒一併取出。
        """
        self._advance()
        if include_current:
            self._finish_current(next_second=self._current.second + 1)
        finished = list(self._finished)
        self._finished.clear()
        return finished

    def _order_counts(self, event_id: int) -> OrderCounts:
        self._advance()
        return self._current.orders.setdefault(event_id, OrderCounts())

    def _advance(self) -> None:
        now = int(self._clock())
        if now > self._current.second:
            self._finish_current(next_second=now)

    def _finish_current(self, *, next_second: int) -> None:
        self._finished.append(self._current)
        # 期間沒有任何請求的秒數。時鐘大幅往前調整時，只補上會保留的部分
        first_empty = max(self._current.second + 1, next_second - RETAINED_SECONDS)
        self._finished.extend(SecondMetrics(second) for second in range(first_empty, next_second))
        self._current = SecondMetrics(next_second)
