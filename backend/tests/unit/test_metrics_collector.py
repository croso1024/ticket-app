"""每秒指標的累計，以及合併各副本後的百分位數。"""

import random

import pytest

from app.modules.monitoring.collector import RETAINED_SECONDS, MetricsCollector
from app.modules.monitoring.latency import (
    BUCKET_BOUNDS_MS,
    BUCKET_COUNT,
    bucket_index,
    percentile_ms,
)


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def collector(clock):
    return MetricsCollector(clock)


def buckets_of(durations: list[float]) -> list[int]:
    buckets = [0] * BUCKET_COUNT
    for duration in durations:
        buckets[bucket_index(duration)] += 1
    return buckets


def percentile_of(buckets: list[int], percent: int) -> float | None:
    return percentile_ms(list(enumerate(buckets)), percent)


def counts(collector: MetricsCollector) -> list[tuple[int, int]]:
    return [(item.second, item.request_count) for item in collector.take_finished()]


# 延遲的區間


def test_bounds_cover_one_millisecond_to_one_minute():
    assert BUCKET_BOUNDS_MS[0] == 1
    assert BUCKET_BOUNDS_MS[-2] < 60_000 <= BUCKET_BOUNDS_MS[-1]
    # 已寫入資料庫的陣列長度，改變後無法合併
    assert BUCKET_COUNT == 80


def test_every_duration_belongs_to_a_bucket():
    assert (bucket_index(0), bucket_index(1), bucket_index(1.0001)) == (0, 0, 1)
    for index, bound in enumerate(BUCKET_BOUNDS_MS):
        assert bucket_index(bound) == index
    assert bucket_index(10_000_000) == BUCKET_COUNT - 1


def test_percentiles_of_merged_replicas_are_within_15_percent():
    """一個副本很快、一個很慢。平均兩者的 p95 會得到完全不同的結果。"""
    source = random.Random(1)
    fast = [source.uniform(2, 20) for _ in range(900)]
    slow = [source.uniform(500, 3000) for _ in range(100)]
    merged = [a + b for a, b in zip(buckets_of(fast), buckets_of(slow), strict=True)]
    ordered = sorted(fast + slow)
    for percent in (50, 95, 99):
        exact = ordered[len(ordered) * percent // 100 - 1]
        estimated = percentile_of(merged, percent)
        assert estimated is not None
        assert exact <= estimated <= exact * 1.15 + 1e-9


def test_percentile_of_few_requests():
    assert percentile_of([0] * BUCKET_COUNT, 95) is None
    assert percentile_ms([], 95) is None
    for percent in (50, 95, 99):
        assert percentile_of(buckets_of([1]), percent) == 1
    # 20 個請求中最慢的一個不屬於 p95
    assert percentile_of(buckets_of([1] * 19 + [5000]), 95) == 1
    assert percentile_of(buckets_of([1] * 18 + [5000] * 2), 95) >= 5000


# 每秒的累計


def test_only_finished_seconds_are_taken_and_only_once(clock, collector):
    collector.record_request(is_error=False, duration_ms=1)
    clock.now = 1000.9
    collector.record_request(is_error=True, duration_ms=None)
    assert collector.take_finished() == []
    clock.now = 1001.0
    collector.record_request(is_error=False, duration_ms=1)
    [finished] = collector.take_finished()
    assert (finished.second, finished.request_count, finished.error_count) == (1000, 2, 1)
    # 沒有延遲的請求仍計入請求數與錯誤數
    assert sum(finished.latency_buckets) == 1
    assert collector.take_finished() == []


def test_seconds_without_requests_are_included(clock, collector):
    collector.record_request(is_error=False, duration_ms=1)
    clock.now = 1003.5
    assert counts(collector) == [(1000, 1), (1001, 0), (1002, 0)]


def test_orders_are_counted_per_event(clock, collector):
    collector.record_order_created(7)
    collector.record_order_created(7)
    collector.record_seats_unavailable(7)
    collector.record_seats_unavailable(8)
    clock.now = 1002
    first, second = collector.take_finished()
    assert {key: (item.created, item.unavailable) for key, item in first.orders.items()} == {
        7: (2, 1),
        8: (0, 1),
    }
    assert second.orders == {}


@pytest.mark.parametrize("step_back", [1, 5, 3600])
def test_clock_moving_back_never_reuses_a_finished_second(clock, collector, step_back):
    collector.record_request(is_error=False, duration_ms=1)
    clock.now = 1001.5
    assert counts(collector) == [(1000, 1)]
    clock.now -= step_back
    collector.record_request(is_error=False, duration_ms=1)
    assert counts(collector) == []
    # 時鐘追上之後才結束，期間的請求都計入同一秒
    clock.now = 1002
    assert counts(collector) == [(1001, 1)]


def test_clock_jumping_forward_does_not_create_unlimited_seconds(clock, collector):
    collector.record_request(is_error=False, duration_ms=1)
    clock.now += 1_000_000
    seconds = [second for second, _ in counts(collector)]
    last = int(clock.now) - 1
    assert seconds == list(range(last - RETAINED_SECONDS + 1, last + 1))


def test_current_second_is_taken_when_stopping(clock, collector):
    collector.record_request(is_error=False, duration_ms=1)
    [finished] = collector.take_finished(include_current=True)
    assert (finished.second, finished.request_count) == (1000, 1)
