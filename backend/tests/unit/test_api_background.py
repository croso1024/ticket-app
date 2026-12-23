"""API 程序內的背景工作：意外結束時不可悄悄停止，否則座位圖不再更新，服務卻顯示正常。"""

import asyncio
import signal
from types import SimpleNamespace

import pytest

from app.api.app import _running_in_background
from app.worker.runner import WorkerTask, WorkerTaskStoppedError


class Logs:
    def __init__(self) -> None:
        self.events: list[str] = []

    def error(self, event: str, **_) -> None:
        self.events.append(event)

    warning = info = error


@pytest.fixture
def raised(monkeypatch) -> list[signal.Signals]:
    signals: list[signal.Signals] = []
    monkeypatch.setattr("app.api.app.signal.raise_signal", signals.append)
    return signals


async def run_background(run_once, *, seconds: float) -> Logs:
    logs = Logs()
    runtime = SimpleNamespace(logs=logs)
    async with _running_in_background(runtime, [WorkerTask("task", 0.01, run_once)]):  # type: ignore[arg-type]
        await asyncio.sleep(seconds)
    return logs


async def test_failures_are_retried_and_stopping_is_not_an_error(raised):
    attempts = 0

    async def fail_once(_) -> bool:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("測試")
        return False

    logs = await run_background(fail_once, seconds=0.7)
    assert attempts > 1
    assert logs.events == ["worker_task_failed"]
    assert raised == []


async def test_process_is_stopped_when_a_loop_ends_unexpectedly(raised):
    """`CancelledError` 不是一般的例外，迴圈會因此結束而不會重試。"""

    async def cancelled(_) -> bool:
        raise asyncio.CancelledError

    with pytest.raises(WorkerTaskStoppedError):
        await run_background(cancelled, seconds=0.1)
    assert raised == [signal.SIGTERM]
