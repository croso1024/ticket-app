"""在測試程序內執行一次背景工作，使用獨立的連線池，如同另一個 worker 程序。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import get_args

from app.runtime import Runtime, create_runtime
from app.worker.runner import WorkerTask
from app.worker.tasks import WorkerKind, get_tasks
from tests.support.api import make_settings


@asynccontextmanager
async def running_worker(database_url: str, **settings: object) -> AsyncIterator[Runtime]:
    async with create_runtime(make_settings(database_url, **settings), "worker") as runtime:
        yield runtime


async def run_task(runtime: Runtime, name: str) -> bool:
    """執行一次指定名稱的工作。以名稱取得，因此沒有登記的工作會失敗。"""
    tasks = [task for kind in get_args(WorkerKind) for task in get_tasks(kind, runtime.settings)]
    [task] = [task for task in tasks if task.name == name]
    assert isinstance(task, WorkerTask)
    return await task.run_once(runtime)
