"""兩種 worker 負責的工作。業務邏輯放在各模組，這裡只登記。"""

from collections.abc import Mapping, Sequence
from typing import Literal

from app.worker.runner import WorkerTask

WorkerKind = Literal["short", "batch"]

TASKS: Mapping[WorkerKind, Sequence[WorkerTask]] = {
    # 短週期：逾時釋放、付款查詢、退款、座位事件編號（docs/PLAN.md 第 4 項）
    "short": (),
    # 批次：匯入（第 6 項）、報表匯出（第 10 項）
    "batch": (),
}
