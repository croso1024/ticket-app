"""持續下單與編號時取得座位狀態。"""

import asyncio

import pytest

from tests.support.accounts import sign_in
from tests.support.api import warm_up
from tests.support.events import create_published
from tests.support.orders import cancel_order, request_order, sign_in_many
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")


async def test_status_always_includes_the_events_up_to_its_number(api, database_url, sql):
    """序號與座位狀態必須取自同一個快照。

    若序號較新，客戶端會以為已套用其中的事件而略過，座位就一直停在錯誤的狀態，而且無法察覺。
    """
    owner = await sign_in(api)
    event = await create_published(api, owner, seats=20)
    buyers = await sign_in_many(8, api)
    await warm_up(api)
    stop = asyncio.Event()

    async def keep_numbering(worker) -> None:
        while not stop.is_set():
            await run_task(worker, "number_seat_events")

    async def keep_buying(buyer) -> None:
        while not stop.is_set():
            response = await request_order(buyer, event, quantity=2)
            if response.status_code == 201:
                await cancel_order(buyer, response.json())

    async def read_statuses() -> list[dict]:
        url = f"/events/{event['id']}/seats/status"
        return [(await owner.client.get(url)).json() for _ in range(100)]

    async with running_worker(database_url) as worker:
        background = [keep_numbering(worker), *map(keep_buying, buyers)]
        tasks = [asyncio.create_task(work) for work in background]
        snapshots = await read_statuses()
        stop.set()
        await asyncio.gather(*tasks)

    versions = {
        row["seq"]: (row["seat_id"], row["seat_version"])
        for row in await sql.fetch("SELECT seq, seat_id, seat_version FROM seat_events")
    }
    # 序號持續前進，否則沒有測到同時發生的情況
    assert len({snapshot["seq"] for snapshot in snapshots}) > 20
    for snapshot in snapshots:
        current = {seat["seat_id"]: seat["version"] for seat in snapshot["seats"]}
        for seq in range(1, snapshot["seq"] + 1):
            seat_id, version = versions[seq]
            assert current[seat_id] >= version, (snapshot["seq"], seq)
