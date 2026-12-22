import asyncio
import gc
import hashlib
import hmac
import io
import json
import random

import httpx
import pytest

from app.callbacks import (
    MAX_CONCURRENT_CALLBACKS,
    MAX_IDLE_CONNECTIONS,
    CallbackDispatcher,
    Payment,
    create_http_client,
    occurs,
)
from app.logs import ServiceLogger
from tests.support import CallbackReceiver, FakeSleep, make_settings, wait_until_idle

PAYMENT = Payment(payment_id=9001, amount=10080, request_id="9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d")


def header_value(head: bytes, name: bytes) -> bytes:
    """由原始的請求標頭取得指定欄位的值。"""
    [value] = [
        line.split(b":", 1)[1].strip()
        for line in head.split(b"\r\n")
        if line.lower().startswith(name + b":")
    ]
    return value


class Harness:
    def __init__(self, handler=None, max_concurrency=100, client=None, **settings) -> None:
        self.receiver = CallbackReceiver()
        self.sleep = FakeSleep()
        self.stream = io.StringIO()
        self.client = client or create_http_client(httpx.MockTransport(handler or self.receiver))
        self.dispatcher = CallbackDispatcher(
            make_settings(**settings),
            self.client,
            ServiceLogger(None, stream=self.stream),
            sleep=self.sleep,
            rng=random.Random(1),
            max_concurrency=max_concurrency,
        )

    async def deliver(self, payment: Payment = PAYMENT) -> None:
        await self.dispatcher.schedule(payment)
        await wait_until_idle(self.dispatcher)

    @property
    def logs(self) -> list[dict]:
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]


async def test_sent_bytes_and_signature_match_document_vector():
    harness = Harness()
    await harness.deliver()
    [request] = harness.receiver.requests
    assert request.method == "POST"
    assert str(request.url) == "http://gateway/api/v1/payments/callback"
    assert request.headers["Content-Type"] == "application/json"
    assert request.content == (
        b'{"payment_id":9001,"status":"succeeded","amount":10080,'
        b'"request_id":"9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d"}'
    )
    assert request.headers["X-Payment-Signature"] == (
        "sha256=d932ad3d6e418243cf94156a203787cfe8813a8d3f188fe86edf7761c08aa0c6"
    )


async def test_signature_covers_the_exact_bytes_with_non_ascii_content():
    harness = Harness(callback_secret="金鑰")
    await harness.deliver(Payment(payment_id=16, amount=1, request_id="編號-é"))
    [request] = harness.receiver.requests
    expected = hmac.new("金鑰".encode(), request.content, hashlib.sha256).hexdigest()
    assert request.headers["X-Payment-Signature"] == f"sha256={expected}"
    assert json.loads(request.content) == {
        "payment_id": 16,
        "status": "failed",
        "amount": 1,
        "request_id": "編號-é",
    }


async def test_delay_is_within_configured_range():
    harness = Harness(callback_delay_min_ms=500, callback_delay_max_ms=2000)
    for _ in range(200):
        await harness.dispatcher.schedule(PAYMENT)
    await wait_until_idle(harness.dispatcher)
    seconds = harness.sleep.seconds
    assert len(seconds) == 200
    assert all(0.5 <= value <= 2.0 for value in seconds)
    assert min(seconds) < 0.7 and max(seconds) > 1.8


async def test_nothing_is_sent_before_the_delay_ends():
    harness = Harness()
    harness.sleep.hold()
    await harness.dispatcher.schedule(PAYMENT)
    for _ in range(5):
        await asyncio.sleep(0)
    assert harness.receiver.requests == []
    assert harness.dispatcher.pending == 1

    harness.sleep.release()
    await wait_until_idle(harness.dispatcher)
    assert len(harness.receiver.requests) == 1


async def test_pending_callbacks_survive_garbage_collection():
    harness = Harness()
    harness.sleep.hold()
    for _ in range(50):
        await harness.dispatcher.schedule(PAYMENT)
    await asyncio.sleep(0)
    gc.collect()
    harness.sleep.release()
    await wait_until_idle(harness.dispatcher)
    assert len(harness.receiver.requests) == 50


async def test_duplicate_sends_identical_request_twice():
    harness = Harness(duplicate_rate=100)
    await harness.deliver()
    first, second = harness.receiver.requests
    assert first.content == second.content
    assert first.headers["X-Payment-Signature"] == second.headers["X-Payment-Signature"]
    assert [log["payload"]["duplicate"] for log in harness.logs] == [False, True]


async def test_lost_callback_is_never_sent():
    harness = Harness(callback_loss_rate=100, duplicate_rate=100)
    await harness.deliver()
    assert harness.receiver.requests == []
    [log] = harness.logs
    assert log["event"] == "callback_lost"
    assert log["request_id"] == PAYMENT.request_id


@pytest.mark.parametrize("status_code", [302, 401, 404, 422, 500, 503])
async def test_error_response_is_logged_and_not_retried(status_code):
    harness = Harness()
    harness.receiver.status_code = status_code
    await harness.deliver()
    assert len(harness.receiver.requests) == 1
    [log] = harness.logs
    assert log["event"] == "callback_failed"
    assert log["level"] == "warning"
    assert log["request_id"] == PAYMENT.request_id
    assert log["payload"]["status_code"] == status_code


@pytest.mark.parametrize(
    "error", [httpx.ConnectError("refused"), httpx.ReadTimeout("timeout"), httpx.PoolTimeout("")]
)
async def test_transport_error_is_logged_and_not_retried(error):
    harness = Harness()
    harness.receiver.error = error
    await harness.deliver()
    assert len(harness.receiver.requests) == 1
    [log] = harness.logs
    assert log["event"] == "callback_failed"
    assert log["payload"]["error_type"] == type(error).__name__


async def test_unresponsive_receiver_times_out():
    """以真正的 socket 確認逾時設定有效，不只依賴模擬的例外。"""
    connections = []

    async def never_respond(reader, writer):
        connections.append(writer)
        await reader.read()

    server = await asyncio.start_server(never_respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server, httpx.AsyncClient(timeout=0.05, trust_env=False) as client:
        harness = Harness(client=client, callback_url=f"http://127.0.0.1:{port}/callback")
        await harness.deliver()
        for writer in connections:
            writer.close()
    [log] = harness.logs
    assert log["event"] == "callback_failed"
    assert log["payload"]["error_type"] == "ReadTimeout"


async def test_client_has_a_timeout():
    async with create_http_client() as client:
        assert client.timeout == httpx.Timeout(5.0)


async def test_unexpected_error_is_logged():
    harness = Harness()
    harness.receiver.error = RuntimeError("bug")
    await harness.deliver()
    [log] = harness.logs
    assert log["event"] == "callback_error"
    assert log["payload"]["error_type"] == "RuntimeError"


async def test_concurrent_sends_are_limited():
    active = 0
    peak = 0
    total = 0

    async def slow_receiver(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak, total
        active += 1
        peak = max(peak, active)
        for _ in range(3):
            await asyncio.sleep(0)
        active -= 1
        total += 1
        return httpx.Response(200)

    harness = Harness(handler=slow_receiver, max_concurrency=7)
    for number in range(500):
        await harness.dispatcher.schedule(Payment(number + 1, 100, f"req-{number}"))
    await wait_until_idle(harness.dispatcher)
    assert total == 500
    assert peak == 7


async def test_surplus_connections_are_closed_after_a_burst():
    """平台停頓後恢復時，不可保留所有連線，否則連線池的掃描會占滿 CPU。"""
    release = asyncio.Event()
    all_received = asyncio.Event()
    received = 0
    open_connections = 0

    async def stalled_receiver(reader, writer):
        nonlocal received, open_connections
        open_connections += 1
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                await reader.readexactly(int(header_value(head, b"content-length")))
                received += 1
                if received == MAX_CONCURRENT_CALLBACKS:
                    all_received.set()
                await release.wait()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            open_connections -= 1
            writer.close()

    server = await asyncio.start_server(stalled_receiver, "127.0.0.1", 0, backlog=1024)
    port = server.sockets[0].getsockname()[1]
    async with server, create_http_client() as client:
        harness = Harness(client=client, callback_url=f"http://127.0.0.1:{port}/callback")
        for number in range(MAX_CONCURRENT_CALLBACKS):
            await harness.dispatcher.schedule(Payment(number + 1, 100, f"req-{number}"))
        async with asyncio.timeout(5):
            await all_received.wait()
        # 停頓期間仍可同時送出到上限
        assert open_connections == MAX_CONCURRENT_CALLBACKS

        release.set()
        await wait_until_idle(harness.dispatcher)
        # 伺服器端得知連線關閉需要一點時間。沒有關閉時會在此逾時
        async with asyncio.timeout(2):
            while open_connections > MAX_IDLE_CONNECTIONS:  # noqa: ASYNC110 - 連線關閉時沒有可等待的通知
                await asyncio.sleep(0.01)
        assert open_connections > 0
    assert [log["event"] for log in harness.logs] == ["callback_sent"] * MAX_CONCURRENT_CALLBACKS


async def test_close_abandons_pending_callbacks():
    harness = Harness()
    harness.sleep.hold()
    for _ in range(3):
        await harness.dispatcher.schedule(PAYMENT)
    await harness.dispatcher.close()
    assert harness.dispatcher.pending == 0
    assert harness.receiver.requests == []
    assert harness.logs[-1]["event"] == "callbacks_abandoned"
    assert harness.logs[-1]["payload"] == {"count": 3}


def test_occurs_boundaries_and_ratio():
    rng = random.Random(1)
    assert not any(occurs(0, rng) for _ in range(1000))
    assert all(occurs(100, rng) for _ in range(1000))
    assert 400 < sum(occurs(5, rng) for _ in range(10_000)) < 600
