"""金流的替身與回呼。整合測試不經過金流服務（DESIGN.md「金流的異常」）。"""

import dataclasses
import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.modules.payments.gateway import PaymentGatewayError, PaymentResult
from app.runtime import Runtime
from tests.support.accounts import Account
from tests.support.api import CALLBACK_SECRET, RunningApi

Hook = Callable[[int], Awaitable[None]]


class FakePaymentGateway:
    """記錄所有呼叫。`fail` 為 True 時如同金流服務無法連線。"""

    def __init__(self) -> None:
        self.created: list[tuple[int, int, str]] = []
        self.queried: list[tuple[int, str]] = []
        self.refunded: list[tuple[int, str]] = []
        self.fail = False
        self.result: PaymentResult = "succeeded"
        # 呼叫期間執行，用來檢查當下的狀態
        self.on_call: Hook | None = None

    async def create_payment(self, *, payment_id: int, amount: int, request_id: str) -> None:
        self.created.append((payment_id, amount, request_id))
        await self._respond(payment_id)

    async def get_result(self, *, payment_id: int, request_id: str) -> PaymentResult:
        self.queried.append((payment_id, request_id))
        await self._respond(payment_id)
        return self.result

    async def refund(self, *, payment_id: int, request_id: str) -> None:
        self.refunded.append((payment_id, request_id))
        await self._respond(payment_id)

    async def _respond(self, payment_id: int) -> None:
        if self.on_call is not None:
            await self.on_call(payment_id)
        if self.fail:
            raise PaymentGatewayError("模擬無法連線")


def use_gateway(api: RunningApi, gateway: FakePaymentGateway) -> None:
    api.app.state.runtime = with_gateway(api.runtime, gateway)


def with_gateway(runtime: Runtime, gateway: FakePaymentGateway) -> Runtime:
    return dataclasses.replace(runtime, payments=gateway)


async def request_payment(account: Account, order: dict[str, Any]) -> httpx.Response:
    return await account.client.post(f"/orders/{order['id']}/payments")


async def start_payment(account: Account, order: dict[str, Any]) -> dict[str, Any]:
    """開始付款並確認成功，回傳更新後的訂單。"""
    response = await request_payment(account, order)
    assert response.status_code == 202, response.text
    return response.json()


async def send_callback(
    client: httpx.AsyncClient, order: dict[str, Any], status: str = "succeeded", **changes: Any
) -> httpx.Response:
    """以合法的簽章送出此訂單最近一次付款的結果。"""
    content = {
        "payment_id": order["payment"]["id"],
        "status": status,
        "amount": order["total"],
        "request_id": "payment-request",
    } | changes
    body = json.dumps(content).encode()
    return await client.post("/payments/callback", content=body, headers=signed(body))


def signed(body: bytes, secret: str = CALLBACK_SECRET) -> dict[str, str]:
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Payment-Signature": f"sha256={signature}", "Content-Type": "application/json"}


async def pay(account: Account, order: dict[str, Any]) -> dict[str, Any]:
    """完成付款，回傳付款前的訂單內容（包含付款編號）。"""
    processing = await start_payment(account, order)
    response = await send_callback(account.client, processing)
    assert response.status_code == 200, response.text
    return processing
