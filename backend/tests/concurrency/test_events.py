"""活動在同時操作與程序被終止時的行為。"""

import asyncio
from collections import Counter

import httpx
import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.events.service import lock_event
from app.tools.seats import SeatGenerationError, generate_seats
from tests.support.accounts import sign_in
from tests.support.api import error_code, warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_draft, event_request
from tests.support.processes import KILLED, api_process


async def generate(api, event) -> int:
    async with api.runtime.db.transaction() as connection:
        return await generate_seats(
            connection, event_id=event["id"], zone_code="A", rows=1, seats_per_row=1
        )


async def test_simultaneous_publishing_takes_effect_once(api, sql):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    await warm_up(api)
    responses = await asyncio.gather(
        *(
            owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
            for _ in range(10)
        )
    )
    assert Counter(response.status_code for response in responses) == {200: 10}
    assert {response.json()["version"] for response in responses} == {2}
    assert await sql.fetchval("SELECT version FROM events") == 2


async def test_publishing_waits_for_seats_being_added(api, sql):
    """與匯入使用同一把鎖（I1）：座位尚未提交時，發布必須等待，不可誤判為沒有座位。"""
    owner = await sign_in(api)
    draft = await create_draft(api, owner)
    async with api.runtime.db.transaction() as connection:
        await generate_seats(
            connection, event_id=draft["id"], zone_code="A", rows=1, seats_per_row=1
        )
        publishing = asyncio.create_task(
            owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
        )
        await wait_until_blocked(sql)
        assert not publishing.done()
    assert (await publishing).status_code == 200


async def test_seats_cannot_slip_in_while_publishing(api, sql):
    """發布已鎖定活動後才開始新增座位時，新增的一方必須等待並被拒絕。"""
    owner = await sign_in(api)
    draft = await create_draft(api, owner)
    await generate(api, draft)
    with pause_at(Checkpoint.EVENT_PUBLISH_LOCKED) as gate:
        publishing = asyncio.create_task(
            owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
        )
        await gate.reached()
        generating = asyncio.create_task(generate(api, draft))
        await wait_until_blocked(sql)
        gate.release()
        assert (await publishing).status_code == 200
    with pytest.raises(SeatGenerationError, match="已發布"):
        await generating
    assert await sql.fetchval("SELECT count(*) FROM seats") == 1


async def test_time_spent_waiting_for_the_lock_counts(api, sql):
    """售票在等待鎖的期間結束時，必須以取得鎖之後的時間判斷（E11）。"""
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    async with sql.transaction():
        await sql.execute("SELECT id FROM events FOR UPDATE")
        publishing = asyncio.create_task(
            owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
        )
        await wait_until_blocked(sql)
        # 結束時間晚於發布請求開始的時間，但早於取得鎖的時間
        await sql.execute("UPDATE events SET sale_ends_at = clock_timestamp()")
    response = await publishing
    assert (response.status_code, error_code(response)) == (409, "sale_period_ended")


async def test_locked_event_does_not_block_foreign_key_checks(api, sql):
    """鎖定活動時仍可新增參照它的資料，否則修改活動等操作會擋住同一活動的所有下單。"""
    draft = await create_draft(api, await sign_in(api))
    async with api.runtime.db.transaction() as connection:
        await lock_event(connection, draft["id"])
        await sql.execute("SET lock_timeout = '2s'")
        await sql.execute(
            "INSERT INTO event_zones (event_id, zone_code, price) VALUES ($1, 'NEW', 0)",
            draft["id"],
        )


async def test_killed_after_commit_and_before_response(api, sql, database_url):
    """客戶端沒有收到回應，但活動已建立；重新啟動後可以取得。"""
    owner = await sign_in(api)
    cookies = {"session": owner.client.cookies["session"]}
    with api_process(database_url, CHECKPOINT_KILL_AT=Checkpoint.EVENT_CREATED) as process:
        async with httpx.AsyncClient(base_url=process.base_url, cookies=cookies) as client:
            with pytest.raises(httpx.TransportError):
                await client.post("/events", json=event_request())
        assert process.wait_for_exit() == KILLED
        assert "service_stopped" not in process.output

    event_id = await sql.fetchval("SELECT id FROM events")
    with api_process(database_url) as process:
        async with httpx.AsyncClient(base_url=process.base_url, cookies=cookies) as client:
            response = await client.get(f"/events/{event_id}")
    assert (response.status_code, response.json()["status"]) == (200, "draft")
