"""座位事件的編號：同一活動內由 1 開始連續，且與變更的順序相同。"""

import pytest

from app.modules.realtime import numbering
from tests.support.accounts import sign_in
from tests.support.events import create_published
from tests.support.orders import cancel_order, place_order, seat_ids
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

TASK = "number_seat_events"


@pytest.fixture
async def worker(database_url):
    async with running_worker(database_url) as runtime:
        yield runtime


async def numbered(sql, event) -> list[tuple]:
    rows = await sql.fetch(
        "SELECT seq, seat_id, status FROM seat_events WHERE event_id = $1 ORDER BY seq", event["id"]
    )
    return [tuple(row) for row in rows]


async def test_events_are_numbered_in_the_order_of_changes(api, worker, sql):
    buyer = await sign_in(api)
    event = await create_published(api, buyer, seats=2)
    first, second = await seat_ids(sql, event)
    await cancel_order(buyer, await place_order(buyer, event, seats=[first]))
    await place_order(buyer, event, seats=[second])
    assert await run_task(worker, TASK) is False
    assert await numbered(sql, event) == [
        (1, first, "held"),
        (2, first, "available"),
        (3, second, "held"),
    ]


async def test_numbers_continue_and_are_separate_for_each_event(api, worker, sql):
    buyer = await sign_in(api)
    events = [await create_published(api, buyer) for _ in range(2)]
    for _ in range(2):
        for event in events:
            await place_order(buyer, event, quantity=2)
        await run_task(worker, TASK)
    for event in events:
        assert [seq for seq, *_ in await numbered(sql, event)] == [1, 2, 3, 4]


async def test_backlog_is_numbered_in_batches(api, worker, sql, monkeypatch):
    """worker 停止期間累積的事件分批處理，回傳 True 代表立即處理下一批。"""
    monkeypatch.setattr(numbering, "BATCH_SIZE", 3)
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    await place_order(buyer, event, quantity=4)
    assert await run_task(worker, TASK) is True
    assert [seq for seq, *_ in await numbered(sql, event)] == [1, 2, 3, None]
    assert await run_task(worker, TASK) is False
    assert [seq for seq, *_ in await numbered(sql, event)] == [1, 2, 3, 4]


async def test_nothing_to_number(worker):
    assert await run_task(worker, TASK) is False
