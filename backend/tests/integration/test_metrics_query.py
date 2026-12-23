"""查詢每秒指標：合併副本、沒有資料與沒有流量的分辨、區間的範圍。"""

from datetime import datetime, timedelta

import pytest

from app.core.database import Database
from app.modules.auth.roles import Role
from app.modules.monitoring.metrics import MetricsReader
from app.modules.monitoring.models import MetricPoint
from tests.support.accounts import sign_in
from tests.support.api import error_code, make_settings, running_api
from tests.support.metrics import add_orders, add_second
from tests.support.waiting import wait_until_equal


@pytest.fixture
async def reader(database_url):
    """不啟動 API，否則它也會寫入自己的指標。"""
    db = Database(database_url, application_name="tests", pool_size=1)
    yield MetricsReader(db, make_settings(database_url))
    await db.close()


@pytest.fixture
async def base(sql) -> datetime:
    """測試開始時的整秒。寫入與讀取可能跨過下一秒，因此都以此為準，不使用當下的時間。"""
    return await sql.fetchval("SELECT date_trunc('second', now())")


async def read(
    reader: MetricsReader, base: datetime, window_seconds: int = 30
) -> dict[int, MetricPoint]:
    """以「`base` 的幾秒前」為 key。"""
    result = await reader.list_seconds(window_seconds)
    return {round((base - item.at).total_seconds()): item for item in result.items}


async def test_window_is_complete_and_ends_two_seconds_ago(reader, sql, base):
    """每個副本寫入的時間略有不同，因此不列出最近的兩秒。"""
    # 包含之後幾秒，讀取時一定有「最近兩秒」的資料
    for offset in range(-5, 5):
        await add_second(sql, base + timedelta(seconds=offset), durations=[1])
    result = await reader.list_seconds(30)
    last = result.server_time.replace(microsecond=0) - timedelta(seconds=2)
    # 由舊到新，沒有資料的秒數也包含在內
    assert [item.at for item in result.items] == [
        last - timedelta(seconds=29 - offset) for offset in range(30)
    ]
    assert (result.items[-1].rps, result.items[0].rps) == (1, None)


async def test_replicas_are_merged(reader, sql, base):
    """百分位數以相加後的次數計算。平均兩個副本的 p95 會得到完全不同的結果。"""
    at = base - timedelta(seconds=5)
    await add_second(sql, at, instance="a", durations=[10] * 90, errors=1, connections=30)
    await add_second(sql, at, instance="b", durations=[2000] * 10, errors=4, connections=12)
    await add_orders(sql, at, instance="a", event_id=1, created=6, unavailable=1)
    await add_orders(sql, at, instance="b", event_id=1, created=1, unavailable=1)
    await add_orders(sql, at, instance="b", event_id=2, unavailable=1)
    point = (await read(reader, base))[5]
    assert (point.rps, point.connections, point.error_rate) == (100, 42, 0.05)
    # 全站合計
    assert point.purchase_failure_rate == 0.3
    assert point.latency_ms is not None
    assert 10 <= point.latency_ms.p50 <= 12
    assert 2000 <= point.latency_ms.p95 <= 2300
    assert 2000 <= point.latency_ms.p99 <= 2300


async def test_no_traffic_is_not_the_same_as_no_data(reader, sql, base):
    await add_second(sql, base - timedelta(seconds=5), connections=2)
    points = await read(reader, base)
    empty = {"rps": None, "error_rate": None, "latency_ms": None, "connections": None}
    assert points[4].model_dump(exclude={"at"}) == empty | {"purchase_failure_rate": None}
    idle = empty | {"rps": 0, "connections": 2, "purchase_failure_rate": None}
    assert points[5].model_dump(exclude={"at"}) == idle


async def test_replica_with_a_slow_clock_is_added_later(reader, sql, base):
    """圖表使用副本的本機時間：慢 20 秒的副本，數據會落在 20 秒前，不會重複或遺漏。"""
    for ago in range(40):
        at = base - timedelta(seconds=ago)
        await add_second(sql, at, instance="a", durations=[1])
        await add_second(sql, at - timedelta(seconds=20), instance="slow", durations=[1])
    points = await read(reader, base, 25)
    assert {points[ago].rps for ago in range(2, 20)} == {1}
    assert {points[ago].rps for ago in range(20, 25)} == {2}


async def test_thresholds_follow_the_settings(database_url):
    settings = make_settings(
        database_url,
        alert_error_rate_percent=2.5,
        alert_latency_ms=1500,
        alert_purchase_failure_rate_percent=60,
    )
    async with running_api(settings) as api:
        response = await (await sign_in(api, Role.ADMIN)).client.get("/admin/metrics")
    assert response.json()["thresholds"] == {
        "error_rate": 0.025,
        "p95_ms": 1500,
        "purchase_failure_rate": 0.6,
    }


async def test_endpoint(api):
    admin = (await sign_in(api, Role.ADMIN)).client
    response = await admin.get("/admin/metrics")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (len(body["items"]), body["next_cursor"]) == (300, None)
    last = datetime.fromisoformat(body["items"][-1]["at"])
    server_time = datetime.fromisoformat(body["server_time"])
    assert timedelta(seconds=2) <= server_time - last < timedelta(seconds=3)

    async def has_own_requests() -> bool:
        items = (await admin.get("/admin/metrics?window_seconds=10")).json()["items"]
        assert len(items) == 10
        return any(item["rps"] and item["latency_ms"]["p95"] >= 1 for item in items)

    await wait_until_equal(has_own_requests, True)


@pytest.mark.parametrize("window", ["0", "901", "x", "1.5"])
async def test_invalid_window(api, window):
    admin = (await sign_in(api, Role.ADMIN)).client
    response = await admin.get(f"/admin/metrics?window_seconds={window}")
    assert (response.status_code, error_code(response)) == (422, "validation_failed")


async def test_stuck_query_does_not_block_later_requests(api, sql):
    """所有人共用同一次讀取，沒有時間上限時會一直等待，資料庫恢復後也不會好。"""
    admin = (await sign_in(api, Role.ADMIN)).client
    async with sql.transaction():
        await sql.execute("LOCK TABLE metric_seconds")
        response = await admin.get("/admin/metrics")
        assert (response.status_code, error_code(response)) == (503, "service_unavailable")

    async def status() -> int:
        return (await admin.get("/admin/metrics")).status_code

    await wait_until_equal(status, 200)
