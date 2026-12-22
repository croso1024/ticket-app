import io
import json

import httpx
import pytest

from app.core.logs import ServiceLogger
from app.modules.payments.gateway import (
    HttpPaymentGateway,
    PaymentGatewayError,
    create_payment_http_client,
)


class PaymentServiceStub:
    def __init__(self, status_code: int = 200, body: object = None) -> None:
        self.requests: list[httpx.Request] = []
        self.status_code = status_code
        self.body = body
        self.error: Exception | None = None
        client = create_payment_http_client(
            "http://payment-service:8000", timeout_seconds=1, transport=httpx.MockTransport(self)
        )
        self.gateway = HttpPaymentGateway(client, ServiceLogger("api", None, stream=io.StringIO()))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status_code, json=self.body)


async def test_create_payment_sends_agreed_content():
    stub = PaymentServiceStub(202, {"payment_id": 9001})
    await stub.gateway.create_payment(payment_id=9001, amount=10080, request_id="req-1")
    [request] = stub.requests
    assert (request.method, request.url.path) == ("POST", "/payments")
    assert json.loads(request.content) == {
        "payment_id": 9001,
        "amount": 10080,
        "request_id": "req-1",
    }
    assert request.headers["X-Request-ID"] == "req-1"


@pytest.mark.parametrize("status", ["succeeded", "failed"])
async def test_get_result(status):
    stub = PaymentServiceStub(200, {"payment_id": 16, "status": status})
    assert await stub.gateway.get_result(payment_id=16, request_id="req-1") == status
    [request] = stub.requests
    assert (request.method, request.url.path) == ("GET", "/payments/16")
    assert request.headers["X-Request-ID"] == "req-1"


async def test_refund():
    stub = PaymentServiceStub(200, {"payment_id": 16, "status": "refunded"})
    await stub.gateway.refund(payment_id=16, request_id="req-1")
    [request] = stub.requests
    assert (request.method, request.url.path) == ("POST", "/payments/16/refund")
    assert request.headers["X-Request-ID"] == "req-1"


CALLS = {
    "create_payment": lambda gateway: gateway.create_payment(
        payment_id=1, amount=1, request_id="r"
    ),
    "get_result": lambda gateway: gateway.get_result(payment_id=1, request_id="r"),
    "refund": lambda gateway: gateway.refund(payment_id=1, request_id="r"),
}


@pytest.mark.parametrize("operation", CALLS)
@pytest.mark.parametrize(
    ("status_code", "body"),
    [(503, {"detail": "模擬退款失敗"}), (200, {"status": "processing"}), (202, ["unexpected"])],
)
async def test_unexpected_response_is_not_treated_as_a_result(operation, status_code, body):
    # create_payment 只看狀態碼與內容是否為物件，因此 202 搭配陣列才算不符合
    stub = PaymentServiceStub(status_code, body)
    with pytest.raises(PaymentGatewayError):
        await CALLS[operation](stub.gateway)


@pytest.mark.parametrize("operation", CALLS)
async def test_connection_failure_is_wrapped(operation):
    stub = PaymentServiceStub()
    stub.error = httpx.ReadTimeout("逾時")
    with pytest.raises(PaymentGatewayError, match="ReadTimeout"):
        await CALLS[operation](stub.gateway)
