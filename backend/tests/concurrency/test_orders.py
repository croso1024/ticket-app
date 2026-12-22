"""大量使用者同時下單時，座位不重複售出、限購與冪等仍然正確。"""

import asyncio
from collections import Counter
from datetime import datetime

import asyncpg
import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.events.service import lock_event
from app.modules.orders import idempotency
from tests.support.accounts import log_in, sign_in
from tests.support.api import make_settings, running_api, warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_published
from tests.support.orders import (
    let_hold_expire,
    outcome,
    place_order,
    request_order,
    seat_ids,
    sign_in_many,
)

pytestmark = pytest.mark.usefixtures("consistent_data")


@pytest.fixture
async def replicas(database_url):
    """兩個 API 副本，各自擁有連線池。"""
    settings = make_settings(database_url)
    async with running_api(settings) as first, running_api(settings) as second:
        yield first, second


async def test_many_users_for_the_same_seat(replicas, sql):
    """20 人同時搶同一個座位，只有一人成功，其餘都得到明確的失敗原因。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]))
    [seat, *_] = await seat_ids(sql, event)
    buyers = await sign_in_many(20, *replicas)
    await warm_up(*replicas)
    responses = await asyncio.gather(
        *(request_order(buyer, event, seats=[seat]) for buyer in buyers)
    )
    assert Counter(map(outcome, responses)) == {"201": 1, "seats_unavailable": 19}
    assert await sql.fetchval("SELECT count(*) FROM orders") == 1


async def test_overlapping_seats_are_all_or_nothing(replicas, sql):
    """每人要的座位都與別人部分重疊，不可有人只取得一部分，也不可 deadlock。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]), seats=10)
    seats = await seat_ids(sql, event)
    buyers = await sign_in_many(20, *replicas)
    await warm_up(*replicas)
    wanted = [[seats[(i + step) % 10] for step in range(3)] for i in range(20)]
    responses = await asyncio.gather(
        *(
            request_order(buyer, event, seats=selection[:: 1 if i % 2 else -1])
            for i, (buyer, selection) in enumerate(zip(buyers, wanted, strict=True))
        )
    )
    outcomes = Counter(map(outcome, responses))
    assert outcomes.keys() == {"201", "seats_unavailable"}
    # 10 個座位最多 3 筆 3 張的訂單
    assert 1 <= outcomes["201"] <= 3


async def test_allocation_in_the_same_zone_never_conflicts(replicas, sql):
    """座位剛好足夠時，每個人都必須配到不同的座位，不可因為選到相同的座位而失敗。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]), seats=40)
    buyers = await sign_in_many(20, *replicas)
    await warm_up(*replicas)
    responses = await asyncio.gather(*(request_order(buyer, event, quantity=2) for buyer in buyers))
    assert Counter(map(outcome, responses)) == {"201": 20}
    assigned = [item["seat_id"] for response in responses for item in response.json()["items"]]
    assert len(set(assigned)) == 40


async def test_allocation_never_oversells(replicas, sql):
    """需求為座位的兩倍時，售出的座位不超過總數，失敗者不占用座位與額度。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]), seats=30)
    buyers = await sign_in_many(20, *replicas)
    await warm_up(*replicas)
    responses = await asyncio.gather(*(request_order(buyer, event, quantity=3) for buyer in buyers))
    outcomes = Counter(map(outcome, responses))
    assert outcomes.keys() == {"201", "seats_unavailable"}
    assert outcomes["201"] <= 10
    held = await sql.fetchval("SELECT count(*) FROM seats WHERE status = 'held'")
    assert held == outcomes["201"] * 3


async def test_same_user_with_different_keys_cannot_exceed_the_limit(replicas, sql):
    """Q3 第 2 題：同一人以不同的 key 同時送出，合計超過 4 張時只有一部分成功。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]), seats=40)
    buyer = await sign_in(replicas[0])
    another_device = type(buyer)(buyer.user, await log_in(replicas[1], buyer.user))
    await warm_up(*replicas)
    responses = await asyncio.gather(
        *(
            request_order(device, event, quantity=2)
            for _ in range(5)
            for device in (buyer, another_device)
        )
    )
    assert Counter(map(outcome, responses)) == {"201": 2, "purchase_limit_exceeded": 8}
    assert await sql.fetchval("SELECT count(*) FROM seats WHERE status = 'held'") == 4


async def test_limit_waits_for_an_uncommitted_order(api, sql):
    """前一筆尚未提交時，後一筆必須等待其結果，不可依舊的張數判斷。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer, seats=8)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        first = asyncio.create_task(request_order(buyer, event, quantity=3))
        await gate.reached()
        second = asyncio.create_task(request_order(buyer, event, quantity=3))
        await wait_until_blocked(sql)
        assert not second.done()
        gate.release()
        assert outcome(await first) == "201"
    assert outcome(await second) == "purchase_limit_exceeded"


async def test_hold_starts_after_waiting(api, sql):
    """等待同一人的另一筆訂單時，排隊的時間不計入鎖位期限。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        first = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        second = asyncio.create_task(request_order(buyer, event))
        await wait_until_blocked(sql)
        released_at = await sql.fetchval("SELECT clock_timestamp()")
        gate.release()
        assert outcome(await first) == "201"
    assert datetime.fromisoformat((await second).json()["created_at"]) > released_at


async def test_same_key_sent_at_the_same_time(replicas, sql):
    """相同的 key 同時重送，只建立一筆訂單，其餘得到處理中或相同的訂單。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]), seats=40)
    buyer = await sign_in(replicas[0])
    another_device = type(buyer)(buyer.user, await log_in(replicas[1], buyer.user))
    await warm_up(*replicas)
    responses = await asyncio.gather(
        *(
            request_order(device, event, quantity=1, key="k")
            for _ in range(10)
            for device in (buyer, another_device)
        )
    )
    outcomes = Counter(map(outcome, responses))
    assert outcomes.keys() <= {"201", "idempotency_in_progress"}
    created = [response for response in responses if response.status_code == 201]
    assert len({response.json()["id"] for response in created}) == 1
    assert sum("Idempotency-Replayed" not in response.headers for response in created) == 1
    assert await sql.fetchval("SELECT count(*) FROM orders") == 1


async def test_result_committed_before_the_key_is_locked_is_replayed(api, sql, monkeypatch):
    """第一次的結果在重送的請求即將取得鎖時才提交：重送必須看到結果，不可再處理一次。

    先查詢再取得鎖時，查詢看不到尚未提交的結果，取得鎖之後就會重複下單。
    """
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    lock = idempotency.lock
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        first = asyncio.create_task(request_order(buyer, event, key="k"))
        await gate.reached()

        async def lock_after_the_first_commits(connection, key) -> None:
            gate.release()
            await first
            await lock(connection, key)

        monkeypatch.setattr(idempotency, "lock", lock_after_the_first_commits)
        async with asyncio.timeout(5):
            second = await request_order(buyer, event, key="k")
    assert ((await first).status_code, second.status_code) == (201, 201), second.text
    assert second.headers["Idempotency-Replayed"] == "true"
    assert second.json()["id"] == (await first).json()["id"]
    assert await sql.fetchval("SELECT count(*) FROM orders") == 1


async def test_key_in_progress_is_answered_immediately(api, sql):
    """B16：第一筆仍在處理時不等待。此時無法比對內容，內容不同也得到相同的回覆。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    with pause_at(Checkpoint.ORDER_KEY_LOCKED) as gate:
        first = asyncio.create_task(request_order(buyer, event, key="k"))
        await gate.reached()
        for quantity in (1, 2):
            response = await request_order(buyer, event, quantity=quantity, key="k")
            assert (response.status_code, outcome(response)) == (409, "idempotency_in_progress")
        # 不同的 key 與其他使用者的相同 key 不受影響
        assert outcome(await request_order(buyer, event, key="another")) == "201"
        assert outcome(await request_order(await sign_in(api), event, key="k")) == "201"
        gate.release()
        created = await first
    assert "Idempotency-Replayed" not in created.headers
    replayed = await request_order(buyer, event, key="k")
    assert replayed.json()["id"] == created.json()["id"]


async def test_seat_being_ordered_is_unavailable_without_waiting(api, sql):
    """座位被尚未提交的訂單鎖定時立即失敗，不排隊等待。"""
    buyer, rival = await sign_in(api), await sign_in(api)
    event = await create_published(api, buyer)
    seats = await seat_ids(sql, event)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        first = asyncio.create_task(request_order(buyer, event, seats=seats[:2]))
        await gate.reached()
        async with asyncio.timeout(5):
            response = await request_order(rival, event, seats=seats[1:3])
            assert outcome(response) == "seats_unavailable"
            assert response.json()["error"]["details"] == {"seat_ids": seats[1:2]}
            # 系統配位時跳過被鎖定的座位
            order = await place_order(rival, event, quantity=2)
        assert [item["seat_id"] for item in order["items"]] == seats[2:]
        gate.release()
        assert outcome(await first) == "201"


async def test_ending_the_sale_does_not_wait_for_orders(api, sql):
    """B30：已通過檢查的下單仍成立；停售不需等待進行中的下單，提交後的下單一律拒絕。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        order = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        async with asyncio.timeout(5), api.runtime.db.transaction() as connection:
            await lock_event(connection, event["id"])
            await connection.exec_driver_sql("UPDATE events SET sale_ends_at = clock_timestamp()")
        assert outcome(await request_order(buyer, event)) == "sale_not_open"
        gate.release()
        assert outcome(await order) == "201"


async def test_deleting_the_event_waits_for_orders(api, sql):
    """刪除活動與下單的上鎖順序相同，不可 deadlock，也不可讓任何一方得到系統錯誤。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        order = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        deleting = asyncio.create_task(sql.execute("DELETE FROM events"))
        await asyncio.sleep(0.1)
        assert not deleting.done()
        gate.release()
        assert outcome(await order) == "201"
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await deleting


async def test_order_waits_for_an_uncommitted_deletion(api, sql):
    """活動正在刪除時，下單必須等待其結果並回覆 not_found，不可在寫入時才得到系統錯誤。"""
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    async with api.runtime.db.transaction() as connection:
        await connection.exec_driver_sql("DELETE FROM events")
        order = asyncio.create_task(request_order(buyer, event))
        await wait_until_blocked(sql)
        assert not order.done()
    assert outcome(await order) == "not_found"


async def test_overdue_orders_are_released_once_by_simultaneous_orders(replicas, sql):
    """同一人同時下單，都會清理相同的逾時訂單，座位與額度只能釋放一次。"""
    event = await create_published(replicas[0], await sign_in(replicas[0]), seats=8)
    buyer = await sign_in(replicas[0])
    another_device = type(buyer)(buyer.user, await log_in(replicas[1], buyer.user))
    for _ in range(4):
        await let_hold_expire(sql, await place_order(buyer, event, quantity=1))
    # 每次下單都會清理先前逾時的訂單，因此最後才讓全部同時逾時
    await sql.execute("UPDATE orders SET hold_expires_at = now() - interval '1 second'")
    await warm_up(*replicas)
    responses = await asyncio.gather(
        *(
            request_order(device, event, quantity=1)
            for _ in range(5)
            for device in (buyer, another_device)
        )
    )
    assert Counter(map(outcome, responses)) == {"201": 4, "purchase_limit_exceeded": 6}
