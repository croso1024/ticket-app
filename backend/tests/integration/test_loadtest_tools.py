"""壓測的準備工具，以及一致性檢查的指令。"""

import json
import os
import subprocess
import sys

import pytest

from app.modules.auth.roles import Role
from tests.support.accounts import create_user, sign_in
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
    assert result["unfinished"] == {"orders": 1, "payments": 0, "seat_events": 2}
    assert check_consistency(database_url)[0] == 0


def prepare(database_url: str, output, *arguments: str) -> dict:
    result = run_tool("loadtest", database_url, "--output", str(output), *arguments)
    assert result.returncode == 0, result.stderr
    return json.loads(output.read_text(encoding="utf-8"))


async def test_prepared_users_can_order(api, database_url, tmp_path):
    await create_user(api, email="user@example.com")
    prepared = prepare(database_url, tmp_path / "input.json", "--users", "3")
    assert (len(prepared["seat_ids"]), prepared["zones"]) == (10_000, ["A", "B", "C", "D"])
    assert len(set(prepared["tokens"])) == 3
    for token in prepared["tokens"]:
        response = await api.new_client().post(
            "/orders",
            json={"event_id": prepared["event_id"], "seat_ids": [prepared["seat_ids"].pop()]},
            headers={"Idempotency-Key": "key", "Cookie": f"session={token}"},
        )
        assert response.status_code == 201, response.text


async def test_preparing_again_reuses_the_users(api, sql, database_url, tmp_path):
    await create_user(api, email="user@example.com")
    first = prepare(database_url, tmp_path / "input.json", "--users", "2")
    second = prepare(database_url, tmp_path / "input.json", "--users", "2", "--single-zone")
    assert second["event_id"] != first["event_id"]
    assert (len(second["seat_ids"]), second["zones"]) == (10_000, ["A"])
    # 只有新的憑證有效，角色一律為 User
    assert await sql.fetchval("SELECT count(*) FROM sessions") == 2
    roles = await sql.fetch("SELECT role FROM users WHERE email LIKE 'loadtest-%'")
    assert [row["role"] for row in roles] == [Role.USER.value] * 2
