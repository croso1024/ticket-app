"""兩種 worker 負責的工作。業務邏輯放在各模組，這裡只登記。"""

from collections.abc import Sequence
from typing import Literal

from app.core.config import Settings
from app.modules.orders import expiry
from app.worker.runner import WorkerTask

WorkerKind = Literal["short", "batch"]


def get_tasks(kind: WorkerKind, settings: Settings) -> Sequence[WorkerTask]:
    """輪詢間隔由 `settings` 取得，可用環境變數調整。"""
    interval = settings.worker_poll_interval_seconds
    match kind:
        case "short":
            # 付款查詢、退款（docs/PLAN.md 第 4 項）、座位事件編號（第 7 項）
            return (WorkerTask(expiry.TASK_NAME, interval, expiry.release_expired_orders),)
        case "batch":
            # 匯入（第 6 項）、報表匯出（第 10 項）
            return ()
