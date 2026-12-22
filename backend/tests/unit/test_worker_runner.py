import asyncio
import io
import json
from types import SimpleNamespace

from app.core.context import RequestContext, bind_context, current_context
from app.core.logs import ServiceLogger
from app.worker import runner
from app.worker.runner import WorkerTask, run_tasks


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


async def test_failure_is_logged_and_does_not_stop_any_task():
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
        seen.append(current_context().request_id)
        with bind_context(RequestContext(request_id="req-1")):
            harness.runtime.logs.info("job_done")
        if len(seen) == 2:
            harness.stop.set()
        return len(seen) < 2

    await harness.run(WorkerTask("job", 60, run_once))
    assert seen == [None, None]
    assert [event["request_id"] for event in harness.events] == ["req-1", "req-1"]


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


async def test_stuck_task_is_interrupted_when_stopping(monkeypatch):
    monkeypatch.setattr(runner, "STOP_TIMEOUT_SECONDS", 0.05)
    harness = Harness()

    async def run_once(_) -> bool:
        harness.stop.set()
        await asyncio.Event().wait()
        return False

    await harness.run(WorkerTask("stuck", 60, run_once))
    assert harness.events[-1]["event"] == "worker_task_interrupted"
