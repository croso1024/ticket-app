"""輪詢背景工作。每種工作各自獨立執行，一種工作失敗或變慢時不影響其他工作。"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from app.core.context import RequestContext, bind_context, get_failed_context
from app.core.logs import format_exception
from app.runtime import Runtime

STOP_TIMEOUT_SECONDS = 8.0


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
    await stop.wait()
    if not loops:
        return
    _, unfinished = await asyncio.wait(loops, timeout=STOP_TIMEOUT_SECONDS)
    for loop in unfinished:
        loop.cancel()
        runtime.logs.warning("worker_task_interrupted", task=loop.get_name())
    await asyncio.gather(*unfinished, return_exceptions=True)


async def _poll(runtime: Runtime, task: WorkerTask, stop: asyncio.Event) -> None:
    while not stop.is_set():
        # 每一輪使用新的 context，避免沿用上一筆工作的 request_id
        with bind_context(RequestContext()) as context:
            try:
                has_more = await task.run_once(runtime)
            except Exception as error:
                has_more = False
                with bind_context(get_failed_context(error) or context):
                    runtime.logs.error(
                        "worker_task_failed",
                        task=task.name,
                        error_type=type(error).__name__,
                        traceback=format_exception(error),
                    )
        if has_more:
            # 讓出執行權，避免一種工作持續有積壓時，其他工作無法執行
            await asyncio.sleep(0)
            continue
        try:
            await asyncio.wait_for(stop.wait(), task.interval_seconds)
        except TimeoutError:
            pass
