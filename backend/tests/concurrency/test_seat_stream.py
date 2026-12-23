"""持續搶票時，觀看者反覆斷線重連，最後的畫面必須與資料庫相同。"""

import asyncio
import random

import pytest
from websockets.exceptions import ConnectionClosed

from tests.support.accounts import sign_in
from tests.support.api import make_settings, running_api, warm_up
from tests.support.events import create_published
from tests.support.orders import cancel_order, request_order, sign_in_many
from tests.support.streams import StrictViewer, open_stream, serving
from tests.support.waiting import wait_until_equal
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

SEATS = 40


@pytest.fixture
async def replicas(database_url):
    settings = make_settings(
        database_url, seat_push_interval_seconds=0.02, seat_heartbeat_interval_seconds=0.05
    )
    async with (
        running_api(settings) as first,
        running_api(settings) as second,
        serving(first) as first_server,
        serving(second) as second_server,
    ):
        yield (first, second), (first_server, second_server)


async def test_viewers_end_with_the_same_seats_as_the_database(replicas, database_url, sql):
    """兩個 API 副本、兩個 worker。觀看者每次隨機連到其中一個副本。

    `StrictViewer` 不容許任何空隙，因此同時確認伺服器從未漏送：訂閱與取得座位狀態之間、
    不同副本之間，以及每一批的銜接處。
    """
    apis, servers = replicas
    owner = await sign_in(apis[0])
    event = await create_published(apis[0], owner, seats=SEATS)
    buyers = await sign_in_many(10, *apis)
    viewers = [StrictViewer(account, event["id"]) for account in await sign_in_many(8, *apis)]
    await warm_up(*apis)
    stop_working, stop_watching = asyncio.Event(), asyncio.Event()
    reconnections = 0

    async def keep_numbering(worker) -> None:
        while not stop_working.is_set():
            await run_task(worker, "number_seat_events")

    async def keep_buying(buyer) -> None:
        for _ in range(80):
            response = await request_order(buyer, event, quantity=random.randint(1, 3))
            if response.status_code == 201 and random.random() < 0.8:
                await cancel_order(buyer, response.json())

    async def keep_watching(viewer: StrictViewer) -> None:
        nonlocal reconnections
        while not stop_watching.is_set():
            async with open_stream(random.choice(servers), viewer.account, event["id"]) as stream:
                watching = asyncio.create_task(viewer.watch(stream))
                stopping = asyncio.create_task(stop_watching.wait())
                # 隨機的時間後中斷。買賣結束後不再中斷，必須只靠推送得到最後的變更
                limit = None if stop_working.is_set() else random.uniform(0.02, 0.4)
                await asyncio.wait(
                    [watching, stopping], timeout=limit, return_when=asyncio.FIRST_COMPLETED
                )
                for task in (watching, stopping):
                    task.cancel()
                results = await asyncio.gather(watching, stopping, return_exceptions=True)
                for error in results:
                    if isinstance(error, Exception) and not isinstance(error, ConnectionClosed):
                        raise error
                reconnections += 1

    async def seats_in_database() -> dict[int, tuple[int, str]]:
        rows = await sql.fetch("SELECT id, version, status FROM seats")
        return {row["id"]: (row["version"], row["status"]) for row in rows}

    async with running_worker(database_url) as first, running_worker(database_url) as second:
        numbering = [asyncio.create_task(keep_numbering(worker)) for worker in (first, second)]
        watching = [asyncio.create_task(keep_watching(viewer)) for viewer in viewers]
        await asyncio.gather(*map(keep_buying, buyers))
        stop_working.set()
        await asyncio.gather(*numbering)
        await run_task(first, "number_seat_events")

    expected = await seats_in_database()

    async def viewers_up_to_date() -> list[bool]:
        for task in watching:
            if task.done():
                task.result()
        return [viewer.seats == expected for viewer in viewers]

    await wait_until_equal(viewers_up_to_date, [True] * len(viewers), limit_seconds=5)
    stop_watching.set()
    await asyncio.gather(*watching)
    # 確實斷線多次，且大部分的變更來自推送而不是重新取得
    assert reconnections > 50
    assert sum(viewer.messages for viewer in viewers) > 100
    assert len(expected) == SEATS
