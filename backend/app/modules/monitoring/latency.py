"""延遲的區間。各副本只保存每個區間的請求數，相加後才計算百分位數；各副本的百分位數不可平均。"""

from bisect import bisect_left
from collections.abc import Sequence

# 每個區間的上限，單位為毫秒，由 1 毫秒開始每次乘以 1.15，直到超過 60 秒。
# 修改後會無法與已寫入的資料合併
_GROWTH = 1.15
_MAX_MS = 60_000


def _build_bounds() -> tuple[float, ...]:
    bounds = [1.0]
    while bounds[-1] < _MAX_MS:
        bounds.append(bounds[-1] * _GROWTH)
    return tuple(bounds)


BUCKET_BOUNDS_MS = _build_bounds()
BUCKET_COUNT = len(BUCKET_BOUNDS_MS)


def bucket_index(duration_ms: float) -> int:
    """上限不小於 `duration_ms` 的第一個區間。超過最後一個上限時計入最後一個。"""
    return min(bisect_left(BUCKET_BOUNDS_MS, duration_ms), BUCKET_COUNT - 1)


def percentile_ms(buckets: Sequence[tuple[int, int]], percent: int) -> float | None:
    """`buckets` 為由小到大的區間與其請求數，可省略沒有請求的區間。

    回傳所在區間的上限，因此最多高估 15%。沒有請求時為 None。
    """
    total = sum(count for _, count in buckets)
    if total == 0:
        return None
    # 無條件進位，以整數計算避免浮點數誤差
    rank = max(1, -(-total * percent // 100))
    seen = 0
    for index, count in buckets:
        seen += count
        if seen >= rank:
            return BUCKET_BOUNDS_MS[index]
    raise AssertionError("次數的總和與各區間不符")
