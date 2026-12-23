"""多位 Admin 同時修改彼此：系統永遠至少有一位 Admin（A10）。"""

import asyncio

import httpx
import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.auth.roles import Role
from tests.support.accounts import Account, sign_in
from tests.support.api import error_code, make_settings, running_api, warm_up
from tests.support.database import wait_until_blocked
from tests.support.orders import outcome

CHANGES = [{"is_active": False}, {"role": "user"}]
COUNT_ADMINS = "SELECT count(*) FROM users WHERE role = 'admin' AND is_active"


async def update(operator: Account, target: Account, change: dict) -> httpx.Response:
    return await operator.client.patch(f"/admin/users/{target.user.id}", json=change)


@pytest.mark.parametrize("change", CHANGES)
async def test_admins_modifying_each_other(api, sql, change):
    """兩人都已通過登入與角色的檢查，後處理的一方必須發現自己已不是 Admin。"""
    first, second = [await sign_in(api, Role.ADMIN) for _ in range(2)]
    with pause_at(Checkpoint.USER_UPDATE_LOCKED, limit=1) as gate:
        winner = asyncio.create_task(update(first, second, change))
        await gate.reached()
        loser = asyncio.create_task(update(second, first, change))
        await wait_until_blocked(sql)
        gate.release()
        responses = await asyncio.gather(winner, loser)
    assert [outcome(response) for response in responses] == ["200", "forbidden"]
    assert await sql.fetchval(COUNT_ADMINS) == 1
    assert (await first.client.get("/auth/me")).status_code == 200


async def test_many_admins_across_replicas(database_url, sql):
    """8 位 Admin 分散在兩個副本，同時停用或降級其他所有人，最後剛好剩下一位。"""
    settings = make_settings(database_url)
    async with running_api(settings) as one, running_api(settings) as other:
        admins = [await sign_in((one, other)[index % 2], Role.ADMIN) for index in range(8)]
        await warm_up(one, other)
        responses = await asyncio.gather(
            *(
                update(operator, target, CHANGES[index % 2])
                for index, operator in enumerate(admins)
                for target in admins
                if target is not operator
            )
        )
        assert await sql.fetchval(COUNT_ADMINS) == 1
        remaining = await sql.fetchval("SELECT id FROM users WHERE role = 'admin' AND is_active")
        [survivor] = [admin for admin in admins if admin.user.id == remaining]
        assert (await survivor.client.get("/auth/me")).status_code == 200
    # 失敗的一方不是在登入檢查時，就是在取得鎖之後被拒絕，不會有其他錯誤
    assert {outcome(response) for response in responses} <= {"200", "forbidden", "unauthenticated"}


async def test_disabled_operator_cannot_change_others(api, sql):
    """請求途中被停用的 Admin，對其他人的修改也必須被拒絕。"""
    operator = await sign_in(api, Role.ADMIN)
    target = await sign_in(api)
    with pause_at(Checkpoint.USER_UPDATE_LOCKED) as gate:
        request = asyncio.create_task(update(operator, target, {"role": "admin"}))
        await gate.reached()
        await sql.execute("UPDATE users SET is_active = false WHERE id = $1", operator.user.id)
        gate.release()
        response = await request
    assert (response.status_code, error_code(response)) == (403, "forbidden")
    assert await sql.fetchval("SELECT role FROM users WHERE id = $1", target.user.id) == "user"
