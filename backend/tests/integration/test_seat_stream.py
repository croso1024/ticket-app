"""即時連線：推送、heartbeat、授權、憑證失效與慢速客戶端。"""

import asyncio
import json
import socket
from datetime import UTC, datetime

import pytest
from websockets.exceptions import InvalidStatus

from app.core.database import DatabaseUnavailableError
from app.modules.auth.roles import Role
from app.modules.auth.service import hash_token, set_active, set_role
from app.modules.realtime import router, stream
from tests.support.accounts import Account, log_in, sign_in
from tests.support.api import ALLOWED_ORIGIN, error_code, make_settings, running_api
from tests.support.events import create_draft, create_published
from tests.support.orders import cancel_order, place_order, seat_ids
from tests.support.processes import api_process
from tests.support.streams import (
    hub_of,
    open_stream,
    receive,
    server_connections,
    serving,
    wait_for_close,
)
from tests.support.waiting import wait_until_equal
from tests.support.worker import run_task, running_worker
from tests.unit.test_seat_channel import seat_event


@pytest.fixture
async def api(database_url):
    """縮短間隔，不等待預設的數秒。"""
    settings = make_settings(
        database_url,
        seat_push_interval_seconds=0.02,
        seat_heartbeat_interval_seconds=0.1,
        session_check_interval_seconds=0.1,
    )
    async with running_api(settings) as running:
        yield running


@pytest.fixture
async def server(api):
    async with serving(api) as url:
        yield url


@pytest.fixture
async def viewer(api):
    return await sign_in(api, Role.VIEWER)


@pytest.fixture
async def buyer(api):
    return await sign_in(api)


@pytest.fixture
async def event(api, buyer):
    return await create_published(api, buyer)


@pytest.fixture
async def number_events(database_url):
    """執行一次 worker 的編號。"""
    async with running_worker(database_url) as worker:

        async def number() -> None:
            await run_task(worker, "number_seat_events")

        yield number


async def connections(api) -> int:
    return hub_of(api).connection_count


async def test_changes_are_pushed_to_every_viewer_of_the_event(
    api, server, sql, buyer, viewer, event, number_events
):
    other = await create_published(api, buyer)
    first, second, *_ = await seat_ids(sql, event)
    async with (
        open_stream(server, viewer, event["id"]) as watching,
        open_stream(server, buyer, event["id"]) as also_watching,
        open_stream(server, viewer, other["id"]) as elsewhere,
    ):
        order = await place_order(buyer, event, seats=[first, second])
        await number_events()
        for connection in (watching, also_watching):
            message = await receive(connection, "seats")
            assert (message["from_seq"], message["to_seq"]) == (1, 2)
            # R4：不可包含使用者或訂單的資訊
            assert message["changes"] == [
                {"seat_id": first, "status": "held", "version": 2},
                {"seat_id": second, "status": "held", "version": 2},
            ]
            assert set(message) == {"type", "from_seq", "to_seq", "oldest_change_at", "changes"}
        await cancel_order(buyer, order)
        await number_events()
        message = await receive(watching, "seats")
        assert (message["from_seq"], message["to_seq"]) == (3, 4)

        await place_order(buyer, other, quantity=1)
        await number_events()
        # 只收到自己觀看的活動，序號各自計算
        message = await receive(elsewhere, "seats")
        assert (message["from_seq"], message["to_seq"]) == (1, 1)


async def test_new_connection_starts_from_the_current_position(
    api, server, buyer, event, number_events
):
    """連線之前的變更已包含在座位狀態中，不需推送。"""
    await place_order(buyer, event, quantity=2)
    await number_events()
    async with open_stream(server, buyer, event["id"]) as connection:
        assert (await receive(connection, "heartbeat"))["seq"] == 2
        await place_order(buyer, event, quantity=1)
        await number_events()
        message = await receive(connection, "seats")
        assert (message["from_seq"], message["to_seq"]) == (3, 3)


async def test_heartbeat_reports_events_waiting_too_long(
    api, server, sql, buyer, event, number_events
):
    """R5：worker 停止時序號不再前進，只看序號無法察覺。"""
    async with open_stream(server, buyer, event["id"]) as connection:
        assert (await receive(connection, "heartbeat"))["delayed"] is False
        await place_order(buyer, event)
        # 剛寫入，仍在上限內
        for _ in range(3):
            assert (await receive(connection, "heartbeat"))["delayed"] is False
        await sql.execute("UPDATE seat_events SET created_at = now() - interval '4 seconds'")

        async def delayed() -> bool:
            return (await receive(connection, "heartbeat"))["delayed"]

        await wait_until_equal(delayed, True)
        await number_events()
        await wait_until_equal(delayed, False)


async def test_database_failure_is_reported_and_recovers(
    api, server, buyer, event, number_events, monkeypatch
):
    """讀不到資料庫時連線不中斷，仍持續送出 heartbeat 並標示延遲。恢復後補上所有事件。"""
    source = hub_of(api)._source

    async def fail(*_, **__):
        raise DatabaseUnavailableError

    async with open_stream(server, buyer, event["id"]) as connection:
        with monkeypatch.context() as patch:
            patch.setattr(type(source), "read_new_events", fail)
            patch.setattr(type(source), "find_delayed", fail)
            await place_order(buyer, event, quantity=2)
            await number_events()

            async def delayed() -> bool:
                return (await receive(connection, "heartbeat"))["delayed"]

            await wait_until_equal(delayed, True)
        message = await receive(connection, "seats")
        assert (message["from_seq"], message["to_seq"]) == (1, 2)
        await wait_until_equal(delayed, False)


# 授權（docs/API.md「WebSocket」）。未登入由 test_authorization.py 對所有即時連線逐一檢查


async def test_unknown_or_invisible_events_are_closed_with_4404(api, server, buyer, viewer):
    draft = await create_draft(api, buyer, seats=1)
    for event_id in (draft["id"], 999_999, 0, "abc", 2**70):
        async with open_stream(server, viewer, event_id) as connection:
            assert await wait_for_close(connection) == 4404, event_id
    admin = await sign_in(api, Role.ADMIN)
    for account in (buyer, admin):
        async with open_stream(server, account, draft["id"]) as connection:
            assert (await receive(connection, "heartbeat"))["seq"] == 0
    await wait_until_equal(lambda: connections(api), 0)


async def test_other_websites_cannot_connect(server, buyer, event):
    """A14：瀏覽器會自動附上 cookie，因此必須檢查來源。"""
    async with open_stream(server, buyer, event["id"], origin=ALLOWED_ORIGIN) as connection:
        await receive(connection, "heartbeat")
    with pytest.raises(InvalidStatus) as rejected:
        async with open_stream(server, buyer, event["id"], origin="https://evil.example.com"):
            pass
    assert rejected.value.response.status_code == 403


# 憑證失效（A4）


async def test_logging_out_closes_only_this_device(api, server, buyer, event):
    other_device = Account(buyer.user, await log_in(api, buyer.user))
    async with (
        open_stream(server, buyer, event["id"]) as connection,
        open_stream(server, buyer, event["id"]) as another_tab,
        open_stream(server, other_device, event["id"]) as remaining,
    ):
        await buyer.client.post("/auth/logout")
        assert await wait_for_close(connection, limit_seconds=3) == 4401
        assert await wait_for_close(another_tab, limit_seconds=3) == 4401
        for _ in range(5):
            await receive(remaining, "heartbeat")
        assert await connections(api) == 1


@pytest.mark.parametrize("change", ["停用", "修改角色", "到期"])
async def test_invalidated_sessions_are_disconnected(api, server, sql, viewer, event, change):
    async with open_stream(server, viewer, event["id"]) as connection:
        await receive(connection, "heartbeat")
        if change == "到期":
            await sql.execute("UPDATE sessions SET expires_at = now()")
        else:
            async with api.runtime.db.transaction() as transaction:
                if change == "停用":
                    await set_active(transaction, viewer.user.id, False)
                else:
                    await set_role(transaction, viewer.user.id, Role.USER)
        assert await wait_for_close(connection, limit_seconds=3) == 4401


async def test_deleted_event_closes_the_connection(api, server, sql, buyer):
    draft = await create_draft(api, buyer)
    async with open_stream(server, buyer, draft["id"]) as connection:
        await sql.execute("DELETE FROM events WHERE id = $1", draft["id"])
        assert await wait_for_close(connection, limit_seconds=3) == 4404


# 連線的結束


async def test_leaving_stops_reading_the_event(api, server, buyer, event):
    """沒有人觀看時，不再查詢這場活動。"""
    async with open_stream(server, buyer, event["id"]):
        async with open_stream(server, buyer, event["id"]):
            await wait_until_equal(lambda: connections(api), 2)
        await wait_until_equal(lambda: connections(api), 1)
        assert list(hub_of(api)._channels) == [event["id"]]
    await wait_until_equal(lambda: connections(api), 0)
    assert hub_of(api)._channels == {}


async def test_viewer_joining_during_a_read_is_not_given_outdated_events(
    api, buyer, event, number_events, monkeypatch
):
    """讀取期間所有人離開、又有人加入時，讀到的內容屬於先前的位置，不可推送給新的觀看者。"""
    hub = hub_of(api)
    token_hash = hash_token(buyer.client.cookies["session"])
    source = hub._source
    read = source.read_new_events
    started, released = asyncio.Event(), asyncio.Event()

    async def slow_read(positions):
        events = await read(positions)
        if events and not started.is_set():
            started.set()
            await released.wait()
        return events

    monkeypatch.setattr(source, "read_new_events", slow_read)
    async with hub.subscribe(event["id"], token_hash):
        await place_order(buyer, event, quantity=1)
        await number_events()
        async with asyncio.timeout(5):
            await started.wait()
    await place_order(buyer, event, quantity=2)
    await number_events()
    async with hub.subscribe(event["id"], token_hash) as subscription:
        assert subscription.channel.position == 3
        released.set()
        await place_order(buyer, event, quantity=1)
        await number_events()
        async with asyncio.timeout(5):
            while (message := json.loads(await subscription.next_message()))["type"] != "seats":
                pass
        assert (message["from_seq"], message["to_seq"]) == (4, 4)


async def test_connection_is_logged_when_it_ends(api, server, sql, buyer, event):
    async with open_stream(server, buyer, event["id"]) as connection:
        await receive(connection, "heartbeat")
        await buyer.client.post("/auth/logout")
        await wait_for_close(connection)

    async def logged() -> list[dict]:
        rows = await sql.fetch("SELECT payload FROM service_logs WHERE event = 'websocket_closed'")
        return [
            {
                key: value
                for key, value in json.loads(row["payload"]).items()
                if key != "duration_ms"
            }
            for row in rows
        ]

    await wait_until_equal(
        logged,
        [
            {
                "path": f"/api/v1/events/{event['id']}/seats/stream",
                "accepted": True,
                "close_code": 4401,
                "user_id": buyer.user.id,
            }
        ],
    )


async def test_unexpected_error_closes_the_connection_and_is_logged(
    api, server, sql, buyer, event, monkeypatch
):
    async def fail(*_):
        raise RuntimeError("測試")

    monkeypatch.setattr("app.modules.realtime.router.relay", fail)
    async with open_stream(server, buyer, event["id"]) as connection:
        assert await wait_for_close(connection) == 1011

    async def logged() -> int:
        return await sql.fetchval(
            "SELECT count(*) FROM service_logs WHERE event = 'unhandled_exception'"
        )

    await wait_until_equal(logged, 1)


async def test_messages_from_clients_are_ignored_and_limited(api, server, buyer, event):
    """客戶端不需傳送任何內容。過大的訊息會中斷連線，不可讓伺服器持續接收。"""
    async with open_stream(server, buyer, event["id"]) as connection:
        for content in ("{}", "x" * 4000, b"\x00"):
            await connection.send(content)
        await receive(connection, "heartbeat")
        await connection.send("x" * 5000)
        assert await wait_for_close(connection) == 1009
    await wait_until_equal(lambda: connections(api), 0)


async def test_stopping_the_api_tells_clients_to_reconnect(api, database_url, buyer, event):
    """不可使用 4401 或 4404，否則前端不會重連。"""
    with api_process(database_url) as process:
        server = process.base_url.removesuffix("/api/v1").replace("http", "ws", 1)
        async with open_stream(server, buyer, event["id"]) as connection:
            process.process.terminate()
            assert await wait_for_close(connection) == 1012
        # 有連線時也能正常停止，不需等到被強制終止
        assert await asyncio.to_thread(process.wait_for_exit) is not None
        assert "service_stopped" in process.output


# 慢速客戶端（R3）


async def publish_until(channel, stop: asyncio.Event) -> None:
    """持續發布約 50KB 的訊息，遠快於慢速客戶端能接收的速度。"""
    while not stop.is_set():
        start = channel.position + 1
        channel.publish_events([seat_event(start + index, index) for index in range(1000)])
        await asyncio.sleep(0.001)


async def test_slow_client_is_resynchronized_without_growing_memory(api, server, buyer, event):
    """停止接收時，伺服器不累積訊息，其他客戶端不受影響。恢復後先收到 resync，再收到最新的事件。"""
    stop = asyncio.Event()
    async with (
        open_stream(
            server,
            buyer,
            event["id"],
            sock=small_receive_buffer(server),
            max_queue=1,
            close_timeout=0.1,
        ) as slow,
        open_stream(server, buyer, event["id"]) as fast,
    ):
        await wait_until_equal(lambda: connections(api), 2)
        [channel] = hub_of(api)._channels.values()
        publishing = asyncio.create_task(publish_until(channel, stop))
        seq = 0
        # 慢速客戶端完全不接收期間，另一個客戶端收到的每一則都是連續的
        for _ in range(200):
            message = await receive(fast, "seats")
            assert seq == 0 or message["from_seq"] == seq + 1
            seq = message["to_seq"]
        assert channel._published > 200
        assert len(channel._messages) == api.runtime.settings.seat_backlog_messages
        buffered = max(
            connection.transport.get_write_buffer_size() for connection in server_connections(api)
        )
        assert buffered < 200_000

        received = []
        async with asyncio.timeout(10):
            while "resync" not in received:
                received.append(json.loads(await slow.recv())["type"])
            # 跳過了大部分的訊息
            assert len(received) < 100
            message = await receive(slow, "seats")
            assert message["from_seq"] > seq - 1000 * api.runtime.settings.seat_backlog_messages
        stop.set()
        await publishing


async def test_client_that_never_reads_is_released(api, server, buyer, event, monkeypatch):
    """客戶端當機但連線沒有中斷時，不可一直占用資源。"""
    monkeypatch.setattr(stream, "SEND_TIMEOUT_SECONDS", 0.2)
    stop = asyncio.Event()
    async with open_stream(server, buyer, event["id"], max_queue=1, close_timeout=0.1):
        await wait_until_equal(lambda: connections(api), 1)
        [channel] = hub_of(api)._channels.values()
        publishing = asyncio.create_task(publish_until(channel, stop))
        await wait_until_equal(lambda: connections(api), 0)
        stop.set()
        await publishing


async def test_backlog_in_the_operating_system_is_limited(api, server, buyer, event):
    """訊息的速度接近真實情況時，也必須發現客戶端落後。

    作業系統的傳送緩衝預設會自動增加到數 MB，足以吸收十多秒的訊息，伺服器因此以為都已送達。
    """
    async with open_stream(
        server, buyer, event["id"], sock=small_receive_buffer(server), max_queue=1
    ) as slow:
        await wait_until_equal(lambda: connections(api), 1)
        [channel] = hub_of(api)._channels.values()
        # 共約 2MB，小於預設的上限
        for _ in range(100):
            start = channel.position + 1
            channel.publish_events([seat_event(start + index, index) for index in range(400)])
            await asyncio.sleep(0.005)
        assert (await receive(slow, "resync"))["type"] == "resync"


def small_receive_buffer(server: str) -> socket.socket:
    """接收緩衝很小的連線，讓積壓留在伺服器端。"""
    host, port = server.removeprefix("ws://").split(":")
    client = socket.socket()
    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    client.connect((host, int(port)))
    client.setblocking(False)
    return client


async def test_heartbeat_carries_the_time_it_was_sent(api, server, buyer, event):
    """前端以此發現訊息在途中積壓。第一則於連線後立即送出，作為比較的基準。"""
    async with open_stream(server, buyer, event["id"]) as connection:
        messages = [await receive(connection, "heartbeat") for _ in range(3)]
        await asyncio.sleep(0.5)
        # 已送出但尚未讀取的訊息，保留原本的時間
        late = await receive(connection, "heartbeat")
    times = [datetime.fromisoformat(message["sent_at"]) for message in (*messages, late)]
    assert times == sorted(times)
    assert (datetime.now(UTC) - times[-1]).total_seconds() > 0.3


# 資料庫沒有回應。以鎖定資料表重現：查詢會一直等待，如同連線中斷卻沒有關閉


async def test_unresponsive_read_does_not_block_later_requests(api, sql, buyer, event, monkeypatch):
    """所有觀看者共用同一次讀取，沒有時間上限時會一起停住，資料庫恢復後也不會好。"""
    monkeypatch.setattr("app.modules.realtime.seat_maps.READ_TIMEOUT_SECONDS", 0.2)
    path = f"/events/{event['id']}/seats/status"
    async with sql.transaction():
        await sql.execute("LOCK TABLE seat_events IN ACCESS EXCLUSIVE MODE")
        async with asyncio.timeout(3):
            responses = await asyncio.gather(*(buyer.client.get(path) for _ in range(5)))
        assert {error_code(response) for response in responses} == {"service_unavailable"}
    assert (await buyer.client.get(path)).status_code == 200


async def test_unresponsive_subscription_does_not_block_the_others(
    api, server, sql, buyer, event, number_events, monkeypatch
):
    """推送只有一條資料庫連線，新的訂閱不可一直占用。"""
    monkeypatch.setattr("app.modules.realtime.hub.QUERY_TIMEOUT_SECONDS", 0.2)
    other = await create_published(api, buyer)
    async with open_stream(server, buyer, event["id"]) as watching:
        async with sql.transaction():
            await sql.execute("LOCK TABLE seat_events IN ACCESS EXCLUSIVE MODE")
            with pytest.raises(InvalidStatus):
                async with asyncio.timeout(3), open_stream(server, buyer, other["id"]):
                    pass
        await place_order(buyer, event)
        await number_events()
        assert (await receive(watching, "seats"))["to_seq"] == 1

    async def logged() -> set[str]:
        rows = await sql.fetch("SELECT event FROM service_logs WHERE level = 'error'")
        return {row["event"] for row in rows}

    # 不可記為程式的錯誤，否則會誤導排查方向
    await wait_until_equal(logged, {"database_unavailable"})


# 連線數與客戶端的行為


async def test_connections_are_limited(database_url):
    """每條連線都占用記憶體。超過上限時請前端稍後重試，不影響既有的連線。"""
    settings = make_settings(
        database_url, stream_max_connections=2, seat_heartbeat_interval_seconds=0.1
    )
    async with running_api(settings) as api, serving(api) as server:
        account = await sign_in(api)
        event = await create_published(api, account)
        async with open_stream(server, account, event["id"]) as remaining:
            async with open_stream(server, account, event["id"]) as leaving:
                await receive(leaving, "heartbeat")
                async with open_stream(server, account, event["id"]) as rejected:
                    assert await wait_for_close(rejected) == 1013
            await wait_until_equal(lambda: connections(api), 1)
            async with open_stream(server, account, event["id"]) as accepted:
                await receive(accepted, "heartbeat")
            await receive(remaining, "heartbeat")


async def test_client_that_keeps_sending_is_disconnected(api, server, buyer, event):
    async with open_stream(server, buyer, event["id"]) as connection:
        for _ in range(stream.MAX_RECEIVED_MESSAGES):
            await connection.send("{}")
        assert await wait_for_close(connection) == 1008


async def test_leaving_during_the_handshake_is_not_an_error(
    api, server, sql, buyer, event, monkeypatch
):
    """開賣時授權的查詢需要排隊，使用者此時重新整理很常見，不可記為系統錯誤。"""
    checking, left = asyncio.Event(), asyncio.Event()
    get_event = router.get_event

    async def slow_get_event(*arguments):
        checking.set()
        await left.wait()
        return await get_event(*arguments)

    monkeypatch.setattr(router, "get_event", slow_get_event)
    host, port = server.removeprefix("ws://").split(":")
    _, writer = await asyncio.open_connection(host, int(port))
    writer.write(
        (
            f"GET /api/v1/events/{event['id']}/seats/stream HTTP/1.1\r\nHost: {host}\r\n"
            "Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            f"Cookie: session={buyer.client.cookies['session']}\r\n\r\n"
        ).encode()
    )
    await checking.wait()
    writer.transport.abort()
    await wait_until_equal(lambda: open_sockets(api), 0)
    left.set()

    async def logged() -> list[tuple]:
        rows = await sql.fetch("""
            SELECT event, payload->>'accepted' AS accepted FROM service_logs
            WHERE event IN ('websocket_closed', 'unhandled_exception')
        """)
        return [tuple(row) for row in rows]

    await wait_until_equal(logged, [("websocket_closed", "false")])


async def open_sockets(api) -> int:
    return len(server_connections(api))
