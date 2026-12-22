import asyncio
import io
import json
from types import SimpleNamespace

import pytest

from app.core.context import RequestContext, bind_context, current_context
from app.core.database import DatabaseUnavailableError
from app.core.logs import ServiceLogger
from app.worker import runner
from app.worker.runner import WorkerTask, WorkerTaskStoppedError, process_each, run_tasks


class Harness:
    def __init__(self) -> None:
        self.stream = io.StringIO()
        self.runtime = SimpleNamespace(logs=ServiceLogger("worker", None, stream=self.stream))
        self.stop = asyncio.Event()

    @property
    def events(self) -> list[dict]:
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    async def run(self, *tasks: WorkerTask) -> None:
        async with asyncio.timeout(5):
            await run_tasks(self.runtime, tasks, self.stop)


async def test_without_tasks_waits_until_stopped():
    harness = Harness()
    running = asyncio.create_task(harness.run())
    await asyncio.sleep(0)
    assert not running.done()
    harness.stop.set()
    await running


async def test_runs_again_immediately_while_there_is_more_work():
    harness = Harness()
    remaining = [3]

    async def run_once(_) -> bool:
        remaining[0] -= 1
        if remaining[0] == 0:
            harness.stop.set()
        return remaining[0] > 0

    # 若沒有立即再執行，會等待 60 秒而逾時
    await harness.run(WorkerTask("drain", 60, run_once))
    assert remaining == [0]


async def test_failure_is_logged_and_does_not_stop_any_task(monkeypatch):
    monkeypatch.setattr(runner, "FAILURE_DELAY_SECONDS", 0.001)
    harness = Harness()
    calls = {"broken": 0, "healthy": 0}

    async def broken(_) -> bool:
        calls["broken"] += 1
        raise RuntimeError("boom")

    async def healthy(_) -> bool:
        calls["healthy"] += 1
        if min(calls.values()) >= 2:
            harness.stop.set()
        return False

    await harness.run(WorkerTask("broken", 0.001, broken), WorkerTask("healthy", 0.001, healthy))
    assert calls["broken"] >= 2
    failure = harness.events[0]
    assert (failure["event"], failure["payload"]["task"]) == ("worker_task_failed", "broken")
    assert "RuntimeError: boom" in failure["payload"]["traceback"]


async def test_request_id_does_not_leak_into_the_next_round():
    harness = Harness()
    seen = []

    async def run_once(_) -> bool:
        context = current_context()
        seen.append(context.request_id)
        # 刻意不使用 bind_context，直接修改這一輪的 context
        context.request_id = "req-1"
        if len(seen) == 2:
            harness.stop.set()
        return len(seen) < 2

    await harness.run(WorkerTask("job", 60, run_once))
    assert seen == [None, None]


async def test_failure_is_logged_with_the_request_id_of_the_job():
    """例外離開 bind_context 後才由執行框架記錄，仍須查得到是哪一筆工作（M13）。"""
    harness = Harness()

    async def run_once(_) -> bool:
        harness.stop.set()
        with bind_context(RequestContext(request_id="req-1", parent_request_id="req-0")):
            raise RuntimeError("boom")

    await harness.run(WorkerTask("job", 60, run_once))
    [failure] = harness.events
    assert (failure["event"], failure["request_id"]) == ("worker_task_failed", "req-1")
    assert failure["parent_request_id"] == "req-0"


async def test_repeated_failures_are_retried_less_often():
    task = WorkerTask("job", 0.1, None)
    delays = [runner._delay(task, failures) for failures in (0, 1, 2, 3, 4, 5, 10_000)]
    assert delays == [0.1, 0.5, 1, 2, 4, 5, 5]
    # 間隔原本就較長的工作不會因為失敗而更頻繁
    assert runner._delay(WorkerTask("job", 60, None), 1) == 60


async def test_delay_returns_to_normal_after_a_success(monkeypatch):
    harness = Harness()
    delays = []
    monkeypatch.setattr(runner, "_delay", lambda _, failures: delays.append(failures) or 0.001)
    outcomes = iter([RuntimeError(), RuntimeError(), None, RuntimeError()])

    async def run_once(_) -> bool:
        outcome = next(outcomes, harness)
        if outcome is harness:
            harness.stop.set()
        elif outcome is not None:
            raise outcome
        return False

    await harness.run(WorkerTask("job", 60, run_once))
    assert delays[:4] == [1, 2, 0, 1]


async def test_unavailable_database_is_logged_without_traceback():
    harness = Harness()

    async def run_once(_) -> bool:
        harness.stop.set()
        raise DatabaseUnavailableError from ConnectionRefusedError()

    await harness.run(WorkerTask("job", 60, run_once))
    [failure] = harness.events
    assert (failure["event"], failure["level"]) == ("database_unavailable", "error")
    assert failure["payload"] == {"task": "job", "error_type": "ConnectionRefusedError"}


async def test_process_stops_when_a_task_ends_unexpectedly():
    """等待已取消的 task 會得到 CancelledError，不屬於 Exception，迴圈因此結束。"""
    harness = Harness()
    healthy_finished = []

    async def broken(_) -> bool:
        cancelled = asyncio.create_task(asyncio.sleep(60))
        cancelled.cancel()
        await cancelled
        return False

    async def healthy(_) -> bool:
        # 其他工作仍須正常完成
        await asyncio.sleep(0.05)
        healthy_finished.append(True)
        return False

    with pytest.raises(WorkerTaskStoppedError, match="broken"):
        await harness.run(WorkerTask("broken", 60, broken), WorkerTask("healthy", 60, healthy))
    assert [(e["event"], e["payload"]) for e in harness.events] == [
        ("worker_task_stopped", {"task": "broken"})
    ]
    assert healthy_finished == [True]


async def test_stuck_task_is_interrupted_when_stopping(monkeypatch):
    monkeypatch.setattr(runner, "STOP_TIMEOUT_SECONDS", 0.05)
    harness = Harness()

    async def run_once(_) -> bool:
        harness.stop.set()
        await asyncio.Event().wait()
        return False

    await harness.run(WorkerTask("stuck", 60, run_once))
    assert harness.events[-1]["event"] == "worker_task_interrupted"


async def test_cancelled_item_is_reported_as_a_failure():
    """處理途中等待的 task 被取消時，不可視為成功而沒有任何日誌，也不影響其他筆。"""
    harness = Harness()
    items = [SimpleNamespace(request_id="cancelled"), SimpleNamespace(request_id="healthy")]
    handled = []

    async def handle(_, item) -> None:
        if item.request_id == "cancelled":
            task = asyncio.create_task(asyncio.sleep(60))
            task.cancel()
            await task
        handled.append(item.request_id)

    assert not await process_each(harness.runtime, "test", items, handle, concurrency=1)
    assert handled == ["healthy"]
    [failure] = harness.events
    assert (failure["event"], failure["request_id"]) == ("worker_task_failed", "cancelled")


async def test_cancelling_the_batch_is_not_swallowed():
    harness = Harness()
    items = [SimpleNamespace(request_id="a")]
    started = asyncio.Event()

    async def handle(_, __) -> None:
        started.set()
        await asyncio.sleep(60)

    batch = asyncio.create_task(process_each(harness.runtime, "test", items, handle, concurrency=1))
    await started.wait()
    batch.cancel()
    with pytest.raises(asyncio.CancelledError):
        await batch
