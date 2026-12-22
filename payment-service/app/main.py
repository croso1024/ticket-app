"""模擬金流服務的 HTTP 端點（DESIGN.md「模擬金流」）。"""

import asyncio
import random
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, Path, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt, StrictStr
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.callbacks import CallbackDispatcher, Payment, Sleep, create_http_client, occurs
from app.config import Settings
from app.logs import ServiceLogger
from app.outcome import PaymentStatus, payment_status

BIGINT_MAX = 2**63 - 1

PaymentIdPath = Annotated[int, Path(ge=1, le=BIGINT_MAX)]


class PaymentRequest(BaseModel):
    payment_id: Annotated[StrictInt, Field(ge=1, le=BIGINT_MAX)]
    amount: Annotated[StrictInt, Field(ge=0, le=BIGINT_MAX)]
    request_id: Annotated[StrictStr, Field(min_length=1)]


class PaymentAccepted(BaseModel):
    payment_id: int


class PaymentResult(BaseModel):
    payment_id: int
    status: PaymentStatus


class RefundResult(BaseModel):
    payment_id: int
    status: Literal["refunded"]


class AccessLogMiddleware:
    """記錄每個請求，並從 X-Request-ID 取得 request_id。健康檢查不記錄。"""

    def __init__(self, app: ASGIApp, logs: ServiceLogger) -> None:
        self._app = app
        self._logs = logs

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/health":
            await self._app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        state["request_id"] = Headers(scope=scope).get("X-Request-ID") or None
        started = time.perf_counter()
        status_code = 500

        async def send_and_capture(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self._app(scope, receive, send_and_capture)
        finally:
            log = self._logs.error if status_code >= 500 else self._logs.info
            log(
                "http_request",
                request_id=state["request_id"],
                method=scope["method"],
                path=scope["path"],
                status_code=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )


async def handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    # 不回傳 input：內容可能含有無法編碼的字元，會讓 422 變成 500
    details = [
        {"loc": item["loc"], "msg": item["msg"], "type": item["type"]} for item in error.errors()
    ]
    return JSONResponse({"detail": details}, status_code=422)


def create_app(
    settings: Settings,
    logs: ServiceLogger,
    *,
    http_client: httpx.AsyncClient | None = None,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
) -> FastAPI:
    """建立應用程式。延遲、隨機來源與 HTTP client 可由測試替換。"""
    client = http_client if http_client is not None else create_http_client()
    random_source = rng if rng is not None else random.Random()
    dispatcher = CallbackDispatcher(settings, client, logs, sleep=sleep, rng=random_source)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logs.start()
        logs.info(
            "service_started",
            failure_rate=settings.failure_rate,
            callback_delay_min_ms=settings.callback_delay_min_ms,
            callback_delay_max_ms=settings.callback_delay_max_ms,
            duplicate_rate=settings.duplicate_rate,
            callback_loss_rate=settings.callback_loss_rate,
            refund_failure_rate=settings.refund_failure_rate,
            log_database_configured=settings.log_database_url is not None,
        )
        try:
            yield
        finally:
            await dispatcher.close()
            await client.aclose()
            logs.info("service_stopped")
            await logs.close()

    app = FastAPI(title="模擬金流服務", lifespan=lifespan)
    app.state.dispatcher = dispatcher
    app.add_middleware(AccessLogMiddleware, logs=logs)
    app.add_exception_handler(RequestValidationError, handle_validation_error)

    @app.post("/payments", status_code=202)
    async def create_payment(
        body: PaymentRequest, request: Request, background: BackgroundTasks
    ) -> PaymentAccepted:
        # 付款請求的編號在內容中，優先於標頭
        request.state.request_id = body.request_id
        logs.info(
            "payment_accepted",
            request_id=body.request_id,
            payment_id=body.payment_id,
            amount=body.amount,
        )
        # background 在回應送出後才執行，確保回呼不會早於 202
        background.add_task(
            dispatcher.schedule,
            Payment(payment_id=body.payment_id, amount=body.amount, request_id=body.request_id),
        )
        return PaymentAccepted(payment_id=body.payment_id)

    @app.get("/payments/{payment_id}")
    async def get_payment(payment_id: PaymentIdPath, request: Request) -> PaymentResult:
        status = payment_status(payment_id, settings.failure_rate)
        logs.info(
            "payment_queried",
            request_id=request.state.request_id,
            payment_id=payment_id,
            status=status,
        )
        return PaymentResult(payment_id=payment_id, status=status)

    @app.post(
        "/payments/{payment_id}/refund",
        response_model=RefundResult,
        responses={503: {"description": "模擬退款失敗"}},
    )
    async def refund_payment(
        payment_id: PaymentIdPath, request: Request
    ) -> Response | RefundResult:
        request_id = request.state.request_id
        if occurs(settings.refund_failure_rate, random_source):
            logs.warning("refund_failed", request_id=request_id, payment_id=payment_id)
            return JSONResponse({"detail": "模擬退款失敗"}, status_code=503)
        logs.info("refund_completed", request_id=request_id, payment_id=payment_id)
        return RefundResult(payment_id=payment_id, status="refunded")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
