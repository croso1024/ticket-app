"""一致性檢查的指令。"""

import json
import os
import subprocess
import sys

import pytest

from tests.support.accounts import sign_in
from tests.support.events import create_published
from tests.support.orders import let_hold_expire, place_order
from tests.support.processes import BACKEND_ROOT


def run_tool(name: str, database_url: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", f"app.tools.{name}", *arguments],
        cwd=BACKEND_ROOT,
        env=os.environ | {"DATABASE_URL": database_url},
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )


def check_consistency(database_url: str, *arguments: str) -> tuple[int, dict]:
    result = run_tool("consistency", database_url, *arguments)
    assert result.stdout, result.stderr
    return result.returncode, json.loads(result.stdout)


@pytest.fixture
async def order(api):
    account = await sign_in(api)
    event = await create_published(api, await sign_in(api), seats=3)
    return await place_order(account, event, quantity=2)


async def test_consistent_data_passes(order, database_url):
    code, result = check_consistency(database_url)
    assert (code, result["passed"], result["problems"]) == (0, True, {})
    assert result["totals"] == {
        "orders": {"pending_payment": 1},
        "seats": {"available": 1, "held": 2},
    }


async def test_inconsistent_data_fails(order, sql, database_url):
    await sql.execute("UPDATE purchase_quotas SET seat_count = 1")
    code, result = check_consistency(database_url)
    assert (code, result["passed"]) == (1, False)
    problem = result["problems"]["已占用張數與有效訂單的張數不同"]
    assert (problem["count"], len(problem["examples"])) == (1, 1)


async def test_unfinished_work_fails_only_when_waiting(order, sql, database_url):
    """逾時的訂單沒有被釋放時，資料互相一致，但系統沒有收斂。"""
    await let_hold_expire(sql, order)
    code, result = check_consistency(database_url, "--wait", "0")
    assert (code, result["problems"]) == (1, {})
    assert result["unfinished"] == {"orders": 1, "payments": 0}
    assert check_consistency(database_url)[0] == 0
