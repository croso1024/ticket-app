"""以真正的子程序執行 API 與 worker，用於驗證 kill -9 與之後的收斂。

with api_process(url, CHECKPOINT_KILL_AT=Checkpoint.X) as api:
    ...            # 送出會經過該檢查點的請求
    assert api.wait_for_exit() == KILLED
"""

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from tests.support.api import CALLBACK_SECRET

BACKEND_ROOT = Path(__file__).parents[2]
KILLED = -signal.SIGKILL
START_TIMEOUT_SECONDS = 20.0


class ManagedProcess:
    def __init__(self, process: subprocess.Popen[bytes], output: IO[bytes]) -> None:
        self.process = process
        self._output = output

    @property
    def output(self) -> str:
        self._output.flush()
        return Path(self._output.name).read_text(encoding="utf-8")

    def wait_for_exit(self, timeout: float = 20.0) -> int:
        """回傳結束代碼。被 SIGKILL 終止時為 KILLED。"""
        return self.process.wait(timeout)

    def terminate(self) -> int:
        self.process.terminate()
        return self.wait_for_exit()


class ApiProcess(ManagedProcess):
    def __init__(self, process: subprocess.Popen[bytes], output: IO[bytes], port: int) -> None:
        super().__init__(process, output)
        self.base_url = f"http://127.0.0.1:{port}/api/v1"

    def wait_until_ready(self) -> None:
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"{self.base_url}/health", timeout=1):
                    return
            except OSError:
                time.sleep(0.05)
        raise AssertionError(f"API 沒有在時間內啟動：\n{self.output}")


@contextmanager
def api_process(database_url: str, **environ: str) -> Iterator[ApiProcess]:
    port = _free_port()
    environ = {"API_PORT": str(port), "PAYMENT_CALLBACK_SECRET": CALLBACK_SECRET, **environ}
    with _start(["app.api"], database_url, environ) as (process, output):
        api = ApiProcess(process, output, port)
        api.wait_until_ready()
        yield api


@contextmanager
def worker_process(kind: str, database_url: str, **environ: str) -> Iterator[ManagedProcess]:
    with _start(["app.worker", kind], database_url, environ) as (process, output):
        yield ManagedProcess(process, output)


@contextmanager
def _start(
    module: list[str], database_url: str, environ: dict[str, str]
) -> Iterator[tuple[subprocess.Popen[bytes], IO[bytes]]]:
    with tempfile.NamedTemporaryFile() as output:
        process = subprocess.Popen(
            [sys.executable, "-m", *module],
            cwd=BACKEND_ROOT,
            env=os.environ | {"DATABASE_URL": database_url} | environ,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            yield process, output
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()


def _free_port() -> int:
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        return candidate.getsockname()[1]
