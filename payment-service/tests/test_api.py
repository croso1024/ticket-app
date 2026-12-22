import io
import json
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from app.callbacks import create_http_client
from app.logs import ServiceLogger
from app.main import create_app
from tests.support import (
    CallbackReceiver,
    FakeSleep,
    RecordingWriter,
    make_settings,
    wait_until_idle,
)

REQUEST_ID = "9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d"
VALID_PAYMENT = {"payment_id": 9001, "amount": 10080, "request_id": REQUEST_ID}


class Service:
    """在同一個程序內執行的服務。"""

    def __init__(self, writer: RecordingWriter | None = None, **settings) -> None:
        self.receiver = CallbackReceiver()
        self.sleep = FakeSleep()
        self.stream = io.StringIO()
        self.app = create_app(
            make_settings(**settings),
            ServiceLogger(writer, stream=self.stream, flush_interval=0.001),
            http_client=create_http_client(httpx.MockTransport(self.receiver)),
            sleep=self.sleep,
            rng=random.Random(1),
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(self.app, raise_app_exceptions=False),
            base_url="http://payment-service:8000",
        )

    async def settle(self) -> None:
        await wait_until_idle(self.app.state.dispatcher)

    def logs(self, event: str | None = None) -> list[dict]:
        records = [json.loads(line) for line in self.stream.getvalue().splitlines()]
        return [record for record in records if event is None or record["event"] == event]


@asynccontextmanager
async def running(writer: RecordingWriter | None = None, **settings) -> AsyncIterator[Service]:
    service = Service(writer, **settings)
    async with service.app.router.lifespan_context(service.app), service.client:
        yield service


# 端點


async def test_health():
    async with running() as service:
        response = await service.client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert service.logs("http_request") == []


async def test_create_payment_replies_before_callback():
    async with running() as service:
        service.sleep.hold()
        response = await service.client.post("/payments", json=VALID_PAYMENT)
        assert response.status_code == 202
        assert response.json() == {"payment_id": 9001}
        assert service.receiver.requests == []

        service.sleep.release()
        await service.settle()
        [body] = service.receiver.bodies
    assert json.loads(body) == VALID_PAYMENT | {"status": "succeeded"}


@pytest.mark.parametrize("missing", ["payment_id", "amount", "request_id"])
async def test_missing_field(missing):
    async with running() as service:
        body = {key: value for key, value in VALID_PAYMENT.items() if key != missing}
        response = await service.client.post("/payments", json=body)
        await service.settle()
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", missing]
    assert service.receiver.requests == []


@pytest.mark.parametrize(
    "change",
    [
        {"payment_id": "9001"},
        {"payment_id": 9001.0},
        {"payment_id": True},
        {"payment_id": None},
        {"payment_id": 0},
        {"payment_id": 2**63},
        {"amount": "10080"},
        {"amount": 1.5},
        {"amount": -1},
        {"request_id": 123},
        {"request_id": ""},
    ],
)
async def test_invalid_field(change):
    async with running() as service:
        response = await service.client.post("/payments", json=VALID_PAYMENT | change)
        await service.settle()
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", *change]
    assert service.receiver.requests == []


@pytest.mark.parametrize(
    "content", [b"", b"{", b"[]", b'{"payment_id":1,"amount":1,"request_id":"\\ud800"}']
)
async def test_malformed_body(content):
    async with running() as service:
        response = await service.client.post(
            "/payments", content=content, headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("payment_id", "status"),
    [(16, "failed"), (143, "failed"), (287, "succeeded"), (9001, "succeeded")],
)
async def test_query_returns_design_vectors(payment_id, status):
    async with running() as service:
        response = await service.client.get(f"/payments/{payment_id}")
    assert response.status_code == 200
    assert response.json() == {"payment_id": payment_id, "status": status}


async def test_refund_can_be_repeated():
    async with running() as service:
        for _ in range(3):
            response = await service.client.post("/payments/9001/refund")
            assert response.status_code == 200
            assert response.json() == {"payment_id": 9001, "status": "refunded"}


async def test_simulated_refund_failure():
    async with running(refund_failure_rate=100) as service:
        response = await service.client.post("/payments/9001/refund")
    assert response.status_code == 503
    assert [log["level"] for log in service.logs("refund_failed")] == ["warning"]


async def test_refund_failure_is_decided_on_every_request():
    """同一筆退款不可永遠失敗。"""
    async with running(refund_failure_rate=50) as service:
        codes = {
            (await service.client.post("/payments/9001/refund")).status_code for _ in range(50)
        }
    assert codes == {200, 503}


@pytest.mark.parametrize(
    ("method", "path"), [("GET", "/payments/{}"), ("POST", "/payments/{}/refund")]
)
@pytest.mark.parametrize("payment_id", ["abc", "0", "-1", "1.5", str(2**63)])
async def test_invalid_payment_id_in_path(method, path, payment_id):
    async with running() as service:
        response = await service.client.request(method, path.format(payment_id))
    assert response.status_code == 422


# 回呼與查詢一致


@pytest.mark.parametrize("failure_rate", [0, 10, 50, 100])
async def test_callback_and_query_agree_even_after_restart(failure_rate):
    payment_ids = range(1, 101)
    async with running(failure_rate=failure_rate) as service:
        for payment_id in payment_ids:
            await service.client.post("/payments", json=VALID_PAYMENT | {"payment_id": payment_id})
        await service.settle()
        callbacks = {
            body["payment_id"]: body["status"] for body in map(json.loads, service.receiver.bodies)
        }
        queries = await query_all(service, payment_ids)

    async with running(failure_rate=failure_rate) as restarted:
        queries_after_restart = await query_all(restarted, payment_ids)

    assert len(callbacks) == 100
    assert callbacks == queries == queries_after_restart


async def query_all(service: Service, payment_ids) -> dict[int, str]:
    results = {}
    for payment_id in payment_ids:
        body = (await service.client.get(f"/payments/{payment_id}")).json()
        results[body["payment_id"]] = body["status"]
    return results


# 日誌


async def test_payment_logs_use_request_id_from_body():
    async with running(duplicate_rate=100) as service:
        await service.client.post(
            "/payments", json=VALID_PAYMENT, headers={"X-Request-ID": "from-header"}
        )
        await service.settle()
    logs = [log for log in service.logs() if not log["event"].startswith("service_")]
    assert [log["event"] for log in logs] == [
        "payment_accepted",
        "http_request",
        "callback_sent",
        "callback_sent",
    ]
    assert {log["request_id"] for log in logs} == {REQUEST_ID}


@pytest.mark.parametrize(
    ("method", "path", "event"),
    [
        ("GET", "/payments/9001", "payment_queried"),
        ("POST", "/payments/9001/refund", "refund_completed"),
    ],
)
async def test_query_and_refund_logs_use_request_id_from_header(method, path, event):
    async with running() as service:
        await service.client.request(method, path, headers={"X-Request-ID": REQUEST_ID})
        await service.client.request(method, path)
    assert [log["request_id"] for log in service.logs(event)] == [REQUEST_ID, None]
    access_logs = service.logs("http_request")
    assert [log["request_id"] for log in access_logs] == [REQUEST_ID, None]
    assert access_logs[0]["payload"]["method"] == method
    assert access_logs[0]["payload"]["path"] == path
    assert access_logs[0]["payload"]["status_code"] == 200


async def test_logs_are_saved_to_database():
    writer = RecordingWriter()
    async with running(writer) as service:
        await service.client.post("/payments", json=VALID_PAYMENT)
        await service.settle()
    assert [record.event for record in writer.records] == [
        "service_started",
        "payment_accepted",
        "http_request",
        "callback_sent",
        "service_stopped",
    ]
    assert writer.closed


async def test_database_failure_does_not_affect_service():
    writer = RecordingWriter(error=OSError())
    async with running(writer) as service:
        for payment_id in range(1, 21):
            response = await service.client.post(
                "/payments", json=VALID_PAYMENT | {"payment_id": payment_id}
            )
            assert response.status_code == 202
        await service.settle()
        assert (await service.client.get("/payments/9001")).status_code == 200
        assert (await service.client.post("/payments/9001/refund")).status_code == 200
        assert (await service.client.get("/health")).status_code == 200
        assert len(service.receiver.requests) == 20


async def test_logs_never_contain_sensitive_values():
    settings = {
        "callback_secret": "very-secret-key",
        "log_database_url": "postgresql://logger:db-password@db/ticket",
    }
    async with running(**settings, duplicate_rate=100, refund_failure_rate=100) as service:
        service.receiver.error = httpx.ConnectError("refused")
        await service.client.post("/payments", json=VALID_PAYMENT)
        await service.client.post("/payments", json={})
        await service.client.post("/payments/9001/refund")
        await service.settle()
    output = service.stream.getvalue()
    assert "callback_failed" in output
    assert "very-secret-key" not in output
    assert "db-password" not in output
    assert "sha256=" not in output
