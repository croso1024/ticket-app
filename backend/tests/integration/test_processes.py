"""以真正的子程序驗證啟動、停止與檢查點的自我終止。"""

import subprocess
import sys

import pytest

from app.core.checkpoints import Checkpoint
from tests.support.processes import BACKEND_ROOT, KILLED, api_process, worker_process


def test_checkpoint_kills_the_process_immediately(database_url):
    with worker_process(
        "short", database_url, CHECKPOINT_KILL_AT=Checkpoint.WORKER_STARTED
    ) as worker:
        assert worker.wait_for_exit() == KILLED
        assert "worker_ready" in worker.output
        # 正常停止時一定會輸出，沒有出現代表沒有執行任何清理
        assert "service_stopped" not in worker.output


@pytest.mark.parametrize("kind", ["short", "batch"])
async def test_worker_stops_cleanly(database_url, sql, kind):
    with worker_process(kind, database_url) as worker:
        while "worker_ready" not in worker.output:
            assert worker.process.poll() is None, worker.output
        assert worker.terminate() == 0
        assert "service_stopped" in worker.output
    events = await sql.fetch("SELECT event FROM service_logs WHERE service = 'worker' ORDER BY id")
    assert [row["event"] for row in events] == [
        "service_started",
        "worker_ready",
        "service_stopped",
    ]


def test_api_stops_cleanly(database_url):
    with api_process(database_url) as api:
        api.terminate()
        assert "service_stopped" in api.output


@pytest.mark.parametrize("module", [["app.api"], ["app.worker", "short"], ["app.setup"]])
def test_invalid_environment_refuses_to_start(module):
    result = subprocess.run(
        [sys.executable, "-m", *module],
        cwd=BACKEND_ROOT,
        env={"DATABASE_URL": "mysql://u:db-password@h/d", "CHECKPOINT_KILL_AT": "typo"},
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 1
    assert "DATABASE_URL" in result.stderr
    assert "CHECKPOINT_KILL_AT" in result.stderr
    assert "db-password" not in result.stdout + result.stderr
