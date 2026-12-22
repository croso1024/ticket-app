"""啟動點：python -m app.worker short|batch"""

import argparse
import asyncio
import signal
import sys
from typing import get_args

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.config import ConfigError, Settings
from app.runtime import capture_library_logs, create_runtime
from app.worker.runner import run_tasks
from app.worker.tasks import WorkerKind, get_tasks


async def run(kind: WorkerKind, settings: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signal_number, stop.set)

    async with create_runtime(settings, "worker") as runtime:
        capture_library_logs(runtime.logs)
        tasks = get_tasks(kind, settings)
        runtime.logs.info("worker_ready", kind=kind, tasks=[task.name for task in tasks])
        await checkpoint(Checkpoint.WORKER_STARTED)
        await run_tasks(runtime, tasks, stop)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("kind", choices=get_args(WorkerKind))
    arguments = parser.parse_args()
    try:
        settings = Settings.load()
    except ConfigError as error:
        print("環境變數設定錯誤，拒絕啟動：", file=sys.stderr)
        for problem in error.problems:
            print(f"- {problem}", file=sys.stderr)
        return 1
    asyncio.run(run(arguments.kind, settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
