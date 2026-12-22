"""金流服務的呼叫介面（DESIGN.md「模擬金流」）。

業務邏輯只依賴 `PaymentGateway`，因此可替換為其他金流服務，測試也可替換為替身。
呼叫時不可持有任何資料庫鎖。
"""

import asyncio
from typing import Literal, Protocol

import httpx

from app.core.logs import ServiceLogger

PaymentResult = Literal["succeeded", "failed"]

_RESULTS: tuple[PaymentResult, ...] = ("succeeded", "failed")


class PaymentGatewayError(Exception):
    """無法確定金流服務是否已處理。呼叫端不可視為付款或退款失敗，須稍後重試。"""


class PaymentGateway(Protocol):
    async def create_payment(self, *, payment_id: int, amount: int, request_id: str) -> None:
        """送出付款請求。結果由回呼或 `get_result` 取得。"""

    async def get_result(self, *, payment_id: int, request_id: str) -> PaymentResult:
        """主動查詢付款的最終結果（B21）。"""

    async def refund(self, *, payment_id: int, request_id: str) -> None:
        """退款，可重複呼叫。正常返回代表退款完成。"""


class HttpPaymentGateway:
    """`request_id` 一律為 `payments` 記錄的編號，金流服務以此寫入日誌。"""

    def __init__(
        self, client: httpx.AsyncClient, logs: ServiceLogger, *, timeout_seconds: float
    ) -> None:
        self._client = client
        self._logs = logs
        self._timeout_seconds = timeout_seconds

    async def create_payment(self, *, payment_id: int, amount: int, request_id: str) -> None:
        await self._call(
            "create_payment",
            "POST",
            "/payments",
            expected_status=202,
            payment_id=payment_id,
            request_id=request_id,
            json={"payment_id": payment_id, "amount": amount, "request_id": request_id},
        )

    async def get_result(self, *, payment_id: int, request_id: str) -> PaymentResult:
        body = await self._call(
            "get_result",
            "GET",
            f"/payments/{payment_id}",
            expected_status=200,
            payment_id=payment_id,
            request_id=request_id,
        )
        for result in _RESULTS:
            if body.get("status") == result:
                return result
        raise PaymentGatewayError("金流服務回傳無法辨識的付款結果")

    async def refund(self, *, payment_id: int, request_id: str) -> None:
        body = await self._call(
            "refund",
            "POST",
            f"/payments/{payment_id}/refund",
            expected_status=200,
            payment_id=payment_id,
            request_id=request_id,
        )
        if body.get("status") != "refunded":
            raise PaymentGatewayError("金流服務回傳無法辨識的退款結果")

    async def _call(
        self,
        operation: str,
        method: str,
        path: str,
        *,
        expected_status: int,
        payment_id: int,
        request_id: str,
        json: dict[str, object] | None = None,
    ) -> dict[str, object]:
        try:
            # httpx 的上限分別套用於等待連線與每次讀取，不是整個呼叫的時間
            async with asyncio.timeout(self._timeout_seconds):
                response = await self._client.request(
                    method, path, json=json, headers={"X-Request-ID": request_id}
                )
            # 平台只依狀態碼判斷錯誤，因此不解析錯誤的內容
            if response.status_code == expected_status:
                body = response.json()
                if isinstance(body, dict):
                    return body
            reason = f"status_{response.status_code}"
        except (httpx.HTTPError, TimeoutError, ValueError) as error:
            reason = type(error).__name__
        self._logs.warning(
            "payment_gateway_failed", operation=operation, payment_id=payment_id, reason=reason
        )
        raise PaymentGatewayError(f"{operation} 失敗：{reason}")


def create_payment_http_client(
    base_url: str, *, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        timeout=timeout_seconds,
        transport=transport,
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        # 金流服務位於 Docker 內部網路，不受主機的 proxy 設定影響
        trust_env=False,
    )
