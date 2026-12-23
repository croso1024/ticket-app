"""兩種 worker 負責的工作。業務邏輯放在各模組，這裡只登記。"""

from collections.abc import Sequence
from typing import Literal

from app.core.config import Settings
from app.modules.orders import expiry
from app.modules.payments import jobs as payment_jobs
from app.modules.realtime import numbering
from app.modules.seat_import import jobs as import_jobs
from app.worker.runner import WorkerTask

WorkerKind = Literal["short", "batch"]


def get_tasks(kind: WorkerKind, settings: Settings) -> Sequence[WorkerTask]:
    """輪詢間隔由 `settings` 取得，可用環境變數調整。"""
    interval = settings.worker_poll_interval_seconds
    match kind:
        case "short":
            return (
                WorkerTask(expiry.TASK_NAME, interval, expiry.release_expired_orders),
                WorkerTask(
                    payment_jobs.QUERY_TASK_NAME, interval, payment_jobs.query_payment_results
                ),
                WorkerTask(payment_jobs.REFUND_TASK_NAME, interval, payment_jobs.refund_payments),
                # 決定座位圖多久更新一次，因此有自己的間隔
                WorkerTask(
                    numbering.TASK_NAME,
                    settings.seat_event_numbering_interval_seconds,
                    numbering.number_seat_events,
                ),
            )
        case "batch":
            # 報表匯出於第 10 項加入（docs/PLAN.md）
            return (WorkerTask(import_jobs.TASK_NAME, interval, import_jobs.import_seats),)
