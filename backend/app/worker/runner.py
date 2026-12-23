"""輪詢背景工作。每種工作各自獨立執行，一種工作失敗或變慢時不影響其他工作。"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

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


class ClaimedItem(Protocol):
    """領取的一筆工作。`request_id` 為建立此工作的請求（M13），不屬於單一請求時為 None。"""

    @property
    def request_id(self) -> str | None: ...


async def process_each[Item: ClaimedItem](
    runtime: Runtime,
    task_name: str,
    items: Sequence[Item],
    handle: Callable[[Runtime, Item], Awaitable[None]],
    *,
    concurrency: int,
) -> bool:
    """處理一批工作，每筆的日誌都帶有各自的請求編號，回傳是否全部成功。

    一筆失敗時只記錄錯誤，不影響其他筆，否則一筆異常的資料會擋住之後的所有工作。
    資料庫無法使用時則整批視為失敗，由輪詢的迴圈拉長間隔。
    """
    slots = asyncio.Semaphore(concurrency)

    async def handle_one(item: Item) -> None:
        async with slots:
            with bind_context(RequestContext(request_id=item.request_id)):
                await handle(runtime, item)

    results = await asyncio.gather(*map(handle_one, items), return_exceptions=True)
    errors = [
        (item, error)
        for item, error in zip(items, results, strict=True)
        # 包含 CancelledError：某一筆等待的 task 被取消時，該筆沒有處理完，不可視為成功。
        # 整批被取消時 gather 會直接丟出，不會執行到這裡
        if isinstance(error, BaseException)
    ]
    for _, error in errors:
        if is_database_unavailable(error):
            raise error
    for item, error in errors:
        with bind_context(RequestContext(request_id=item.request_id)):
            _log_failure(runtime, task_name, error)
    return not errors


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
                    _log_failure(runtime, task.name, error)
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


def _log_failure(runtime: Runtime, task_name: str, error: BaseException) -> None:
    if is_database_unavailable(error):
        runtime.logs.error(
            "database_unavailable", task=task_name, error_type=describe_unavailable(error)
        )
        return
    runtime.logs.error(
        "worker_task_failed",
        task=task_name,
        error_type=type(error).__name__,
        traceback=format_exception(error),
    )
