"""每秒指標的收集與寫入（M2、M5、M7、M14）。"""

import asyncio
import dataclasses

import pytest

from app.core.database import Database, DatabaseUnavailableError
from app.modules.monitoring.collector import RETAINED_SECONDS, MetricsCollector
from app.modules.monitoring.writer import MetricsWriter
from tests.support.accounts import sign_in
from tests.support.api import make_settings, running_api
from tests.support.events import create_draft, create_published
from tests.support.metrics import Totals, read_order_counts, read_totals
from tests.support.orders import (
    cancel_order,
    let_hold_expire,
    outcome,
    place_order,
    request_order,
    seat_ids,
)
from tests.support.payments import (
    FakePaymentGateway,
    pay,
    send_callback,
    start_payment,
    use_gateway,
)
from tests.support.streams import open_stream, receive, serving
from tests.support.waiting import wait_until_equal

# 由 API 收集。停止服務時會寫入剩餘的指標，因此離開 `running_api` 的區塊後才檢查


async def test_all_requests_are_written_when_the_service_stops(database_url, sql):
    async with running_api(make_settings(database_url)) as api:
        for _ in range(3):
            assert (await api.client.get("/auth/me")).status_code == 401
        assert (await api.client.get("/health")).status_code == 200
        instance_id = api.runtime.logs.instance_id
    assert await read_totals(sql) == Totals(requests=3, errors=0, with_latency=3)
    # 與日誌使用相同的識別碼
    assert await sql.fetchval("SELECT array_agg(DISTINCT instance_id) FROM metric_seconds") == [
        instance_id
    ]


async def test_seconds_without_requests_are_written_while_running(api, sql):
    """沒有流量時也必須寫入，才能與「沒有資料」分辨。"""

    async def has_seconds() -> bool:
        return await sql.fetchval("SELECT count(*) >= 2 FROM metric_seconds")

    await wait_until_equal(has_seconds, True)
    rows = await sql.fetch("SELECT * FROM metric_seconds ORDER BY second")
    assert {row["request_count"] for row in rows} == {0}
    seconds = [row["second"].timestamp() for row in rows]
    assert seconds == [seconds[0] + offset for offset in range(len(seconds))]


async def test_file_transfers_do_not_count_as_latency(api):
    """上傳與下載的時間取決於使用者的網路，但仍計入請求數。"""
    owner = await sign_in(api)
    event = await create_draft(api, owner)
    # 換成新的收集器，只計算以下的請求
    measured = MetricsCollector()
    api.app.state.runtime = dataclasses.replace(api.runtime, metrics=measured)
    files = {"file": ("seats.csv", b"zone_code,row_label,seat_number\nA,1,1\n")}
    response = await owner.client.post(f"/events/{event['id']}/imports", files=files)
    assert response.status_code == 202, response.text
    import_id = response.json()["id"]
    for path in (
        f"/events/{event['id']}/imports/{import_id}/errors.csv",
        f"/events/{event['id']}/exports/999999/file",
    ):
        assert (await owner.client.get(path)).status_code in (404, 409)
    taken = measured.take_finished(include_current=True)
    assert sum(item.request_count for item in taken) == 3
    assert sum(sum(item.latency_buckets) for item in taken) == 0


async def test_system_errors_are_counted(database_url, sql):
    async with running_api(make_settings(database_url)) as api:
        client = (await sign_in(api)).client
        await sql.execute("ALTER TABLE sessions RENAME TO sessions_unavailable")
        try:
            assert (await client.get("/auth/me")).status_code == 500
        finally:
            await sql.execute("ALTER TABLE sessions_unavailable RENAME TO sessions")
        assert (await client.get("/auth/me")).status_code == 200
    assert (await read_totals(sql)).errors == 1


async def test_only_competition_for_seats_counts_as_a_purchase_failure(database_url, sql):
    """M7：重送、超過限購與非售票期間都不計。"""
    async with running_api(make_settings(database_url)) as api:
        owner, rival = await sign_in(api), await sign_in(api)
        event = await create_published(api, owner, seats=6)
        other = await create_published(api, owner, seats=1)
        [seat, *_] = await seat_ids(sql, event)
        for _ in range(2):
            await place_order(owner, event, seats=[seat], key="created")
        for _ in range(3):
            failed = await request_order(rival, event, seats=[seat], key="taken")
            assert outcome(failed) == "seats_unavailable"
        assert outcome(await request_order(owner, event, quantity=4)) == "purchase_limit_exceeded"
        await place_order(rival, other)
        await sql.execute("UPDATE events SET sale_ends_at = now()")
        assert outcome(await request_order(rival, event)) == "sale_not_open"
    assert await read_order_counts(sql) == {event["id"]: (1, 1), other["id"]: (1, 0)}


async def test_stream_connections_are_counted(api, sql):
    account = await sign_in(api)
    event = await create_published(api, account)

    async def latest() -> int | None:
        return await sql.fetchval(
            "SELECT connection_count FROM metric_seconds ORDER BY second DESC LIMIT 1"
        )

    async with serving(api) as server:
        async with (
            open_stream(server, account, event["id"]) as first,
            open_stream(server, account, event["id"]) as second,
        ):
            await asyncio.gather(receive(first, "heartbeat"), receive(second, "heartbeat"))
            await wait_until_equal(latest, 2)
        await wait_until_equal(latest, 0)


# 寫入失敗與重試


class Clock:
    now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def monitoring_db(database_url):
    db = Database(database_url, application_name="tests", pool_size=1)
    yield db
    await db.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def collector(clock):
    return MetricsCollector(clock)


@pytest.fixture
def writer(monitoring_db, collector):
    return MetricsWriter(monitoring_db, collector, instance_id="a", count_connections=lambda: 3)


async def run_writer(writer: MetricsWriter) -> None:
    [task] = writer.tasks()
    await task.run_once(None)  # type: ignore[arg-type]


async def test_retry_after_a_lost_response_does_not_count_twice(
    monkeypatch, monitoring_db, clock, collector, writer, sql
):
    """已提交但沒有收到結果時會再寫一次。期間新的請求也不可遺漏。"""
    collector.record_request(is_error=True, duration_ms=5)
    collector.record_order_created(7)
    clock.now += 1

    autocommit = monitoring_db.autocommit

    class LosesResponse:
        async def __aenter__(self):
            self._context = autocommit()
            return await self._context.__aenter__()

        async def __aexit__(self, *_):
            await self._context.__aexit__(None, None, None)
            raise DatabaseUnavailableError

    monkeypatch.setattr(monitoring_db, "autocommit", LosesResponse)
    with pytest.raises(DatabaseUnavailableError):
        await run_writer(writer)
    monkeypatch.undo()
    assert (await read_totals(sql)).requests == 1

    collector.record_request(is_error=False, duration_ms=5)
    collector.record_seats_unavailable(7)
    clock.now += 1
    await run_writer(writer)
    assert await read_totals(sql) == Totals(requests=2, errors=1, with_latency=2)
    assert await read_order_counts(sql) == {7: (1, 1)}
    assert await sql.fetchval("SELECT array_agg(connection_count) FROM metric_seconds") == [3, 3]


async def test_metrics_are_kept_while_the_database_is_unavailable(
    monkeypatch, monitoring_db, clock, collector, writer, sql
):
    """最多保留最近 60 秒，恢復後補上。"""

    def unavailable():
        raise DatabaseUnavailableError

    monkeypatch.setattr(monitoring_db, "autocommit", unavailable)
    for _ in range(RETAINED_SECONDS + 10):
        collector.record_request(is_error=False, duration_ms=5)
        clock.now += 1
        with pytest.raises(DatabaseUnavailableError):
            await run_writer(writer)
    monkeypatch.undo()
    await run_writer(writer)
    assert (await read_totals(sql)).requests == RETAINED_SECONDS
    latest = await sql.fetchval("SELECT max(second) FROM metric_seconds")
    assert latest.timestamp() == clock.now - 1


async def test_nothing_is_sent_without_a_finished_second(monkeypatch, monitoring_db, writer):
    """每 0.2 秒檢查一次，不可每次都存取資料庫。"""
    monkeypatch.setattr(monitoring_db, "autocommit", lambda: pytest.fail("不應存取資料庫"))
    await run_writer(writer)


# 付款成功的時間（M14）


@pytest.fixture
async def paying(api, sql):
    use_gateway(api, FakePaymentGateway())
    buyer = await sign_in(api)
    event = await create_published(api, buyer)
    return buyer, await place_order(buyer, event)


async def payment_row(sql):
    return await sql.fetchrow("SELECT status, succeeded_at FROM payments")


async def test_success_time_is_recorded_and_kept_when_cancelled(paying, sql):
    buyer, order = paying
    before = await sql.fetchval("SELECT clock_timestamp()")
    await pay(buyer, order)
    status, succeeded_at = await payment_row(sql)
    assert status == "succeeded"
    assert before < succeeded_at < await sql.fetchval("SELECT clock_timestamp()")
    assert (await cancel_order(buyer, order)).status_code == 200
    # 之後才取消的訂單不是「付款太晚」，時間也不可改變
    assert tuple(await payment_row(sql)) == ("refund_pending", succeeded_at)


@pytest.mark.parametrize(("result", "is_recorded"), [("succeeded", True), ("failed", False)])
async def test_success_time_of_a_late_payment(paying, sql, result, is_recorded):
    buyer, order = paying
    processing = await start_payment(buyer, order)
    await let_hold_expire(sql, order)
    assert (await send_callback(buyer.client, processing, result)).status_code == 200
    assert await sql.fetchval("SELECT status FROM orders") == "expired"
    assert ((await payment_row(sql))["succeeded_at"] is not None) == is_recorded


async def test_failed_payment_has_no_success_time(paying, sql):
    buyer, order = paying
    processing = await start_payment(buyer, order)
    await send_callback(buyer.client, processing, "failed")
    assert tuple(await payment_row(sql)) == ("failed", None)
