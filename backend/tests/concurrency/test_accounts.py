"""帳號在同時操作時的行為。"""

import asyncio
from collections import Counter

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.auth.service import set_active
from tests.support.accounts import PASSWORD, create_user, log_in
from tests.support.api import error_code, make_settings, running_api, warm_up
from tests.support.database import wait_until_blocked


async def test_same_email_registered_at_the_same_time(database_url, sql):
    """分散在兩個 API 副本的 20 個請求，只有一個成功。"""
    account = {"email": "a@example.com", "password": PASSWORD}
    settings = make_settings(database_url)
    async with running_api(settings) as first, running_api(settings) as second:
        await warm_up(first, second)
        responses = await asyncio.gather(
            *(
                api.client.post("/auth/register", json=account)
                for _ in range(10)
                for api in (first, second)
            )
        )
    statuses = Counter(response.status_code for response in responses)
    assert statuses == {201: 1, 409: 19}
    assert await sql.fetchval("SELECT count(*) FROM users") == 1


async def test_disabling_during_login_leaves_no_usable_session(api, sql):
    """密碼驗證後、建立憑證前停用帳號，之後即使重新啟用，也不會留下有效的憑證。"""
    user = await create_user(api)
    credentials = {"email": user.email, "password": PASSWORD}
    with pause_at(Checkpoint.LOGIN_PASSWORD_VERIFIED) as gate:
        login = asyncio.create_task(api.client.post("/auth/login", json=credentials))
        await gate.reached()
        async with api.runtime.db.transaction() as connection:
            await set_active(connection, user.id, False)
        gate.release()
        response = await login
    assert (response.status_code, error_code(response)) == (403, "account_disabled")
    assert await sql.fetchval("SELECT count(*) FROM sessions") == 0


async def test_login_waits_for_an_uncommitted_change(api, sql):
    """停用的 transaction 尚未提交時，登入必須等待其結果，不可依舊的狀態建立憑證。"""
    user = await create_user(api)
    credentials = {"email": user.email, "password": PASSWORD}
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, user.id, False)
        login = asyncio.create_task(api.client.post("/auth/login", json=credentials))
        await wait_until_blocked(sql)
        assert not login.done()
    response = await login
    assert (response.status_code, error_code(response)) == (403, "account_disabled")
    assert await sql.fetchval("SELECT count(*) FROM sessions") == 0


async def test_simultaneous_logins_all_succeed(api, sql):
    user = await create_user(api)
    await asyncio.gather(*(log_in(api, user) for _ in range(10)))
    assert await sql.fetchval("SELECT count(*) FROM sessions") == 10
