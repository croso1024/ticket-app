"""輪詢背景工作。每種工作各自獨立執行，一種工作失敗或變慢時不影響其他工作。"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from app.core.context import RequestContext, bind_context, get_failed_context
from app.core.database import describe_unavailable, is_database_unavailable
from app.core.logs import format_exception
from app.runtime import Runtime

STOP_TIMEOUT_SECONDS = 8.0
# 連續失敗時每次加倍等待。否則資料庫中斷期間會持續輸出錯誤，覆蓋先前的日誌
FAILURE_DELAY_SECONDS = 0.5
MAX_FAILURE_DELAY_SECONDS = 5.0


class WorkerTaskStoppedError(Exception):
    """工作的迴圈意外結束。繼續執行會讓該工作悄悄停止，因此結束程序，由 Docker 重新啟動。"""


@dataclass(frozen=True, slots=True)
class WorkerTask:
    name: str
    # 沒有工作可做時，等待多久再檢查一次
    interval_seconds: float
    # 領取並處理一批工作。回傳 True 代表可能還有工作，立即再執行一次
    run_once: Callable[[Runtime], Awaitable[bool]]


async def run_tasks(runtime: Runtime, tasks: Sequence[WorkerTask], stop: asyncio.Event) -> None:
    """執行到 `stop` 被設定為止。停止時先等待進行中的工作，逾時才中斷。"""
    loops = [asyncio.create_task(_poll(runtime, task, stop), name=task.name) for task in tasks]
    stopping = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait([stopping, *loops], return_when=asyncio.FIRST_COMPLETED)

    stopped_early = [] if stop.is_set() else [loop.get_name() for loop in done]
    for name in stopped_early:
        runtime.logs.error("worker_task_stopped", task=name)
    stop.set()

    if loops:
        _, unfinished = await asyncio.wait(loops, timeout=STOP_TIMEOUT_SECONDS)
        for loop in unfinished:
            loop.cancel()
            runtime.logs.warning("worker_task_interrupted", task=loop.get_name())
    results = await asyncio.gather(*loops, return_exceptions=True)
    if stopped_early:
        causes = [error for error in results if isinstance(error, Exception)]
        raise WorkerTaskStoppedError("、".join(stopped_early)) from next(iter(causes), None)


async def _poll(runtime: Runtime, task: WorkerTask, stop: asyncio.Event) -> None:
    failures = 0
    while not stop.is_set():
        # 每一輪使用新的 context，避免沿用上一筆工作的 request_id
        with bind_context(RequestContext()) as context:
            try:
                has_more = await task.run_once(runtime)
                failures = 0
            except Exception as error:
                has_more = False
                failures += 1
                with bind_context(get_failed_context(error) or context):
                    _log_failure(runtime, task, error)
        if has_more:
            # 讓出執行權，避免一種工作持續有積壓時，其他工作無法執行
            await asyncio.sleep(0)
            continue
        try:
            await asyncio.wait_for(stop.wait(), _delay(task, failures))
        except TimeoutError:
            pass


def _delay(task: WorkerTask, failures: int) -> float:
    if failures == 0:
        return task.interval_seconds
    # 限制次方，避免長時間失敗後數值溢位
    delay = FAILURE_DELAY_SECONDS * 2 ** min(failures - 1, 10)
    return max(task.interval_seconds, min(delay, MAX_FAILURE_DELAY_SECONDS))


def _log_failure(runtime: Runtime, task: WorkerTask, error: Exception) -> None:
    if is_database_unavailable(error):
        runtime.logs.error(
            "database_unavailable", task=task.name, error_type=describe_unavailable(error)
        )
        return
    runtime.logs.error(
        "worker_task_failed",
        task=task.name,
        error_type=type(error).__name__,
        traceback=format_exception(error),
    )
