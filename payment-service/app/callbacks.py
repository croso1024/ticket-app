"""在背景延遲後送出付款結果的回呼，並模擬重複與遺失。

失敗或逾時不重送，由平台主動查詢補上（DESIGN.md B21）。
"""

import asyncio
import json
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.logs import ServiceLogger
from app.outcome import payment_status
from app.signature import SIGNATURE_HEADER, sign

MAX_CONCURRENT_CALLBACKS = 100
# httpx 每次開始與結束請求都會掃描所有連線，成本約為閒置連線數的平方。保留太多時，平台停頓後恢復，
# CPU 會耗在掃描而無法消化積壓的回呼
MAX_IDLE_CONNECTIONS = 20
CALLBACK_TIMEOUT_SECONDS = 5.0

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Payment:
    payment_id: int
    amount: int
    request_id: str


def occurs(rate: int, rng: random.Random) -> bool:
    """以 rate% 的機率回傳 True。"""
    return rng.randrange(100) < rate


def create_http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport,
        timeout=CALLBACK_TIMEOUT_SECONDS,
        limits=httpx.Limits(
            max_connections=MAX_CONCURRENT_CALLBACKS,
            max_keepalive_connections=MAX_IDLE_CONNECTIONS,
        ),
        # 回呼只送往內部的 Gateway，不受主機的 proxy 設定影響
        trust_env=False,
    )


class CallbackDispatcher:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        logs: ServiceLogger,
        *,
        sleep: Sleep = asyncio.sleep,
        rng: random.Random | None = None,
        max_concurrency: int = MAX_CONCURRENT_CALLBACKS,
    ) -> None:
        self._settings = settings
        self._client = client
        self._logs = logs
        self._sleep = sleep
        self._rng = rng if rng is not None else random.Random()
        self._sending = asyncio.Semaphore(max_concurrency)
        # event loop 只保留弱參照，必須自行保存，否則 task 可能在執行途中被回收
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def pending(self) -> int:
        return len(self._tasks)

    async def schedule(self, payment: Payment) -> None:
        # 必須是 async：Starlette 會把同步的 background 函式放到 thread 執行，該處沒有 event loop
        task = asyncio.create_task(self._run(payment))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """放棄尚未送出的回呼。平台會以主動查詢取得結果。"""
        tasks = list(self._tasks)
        if not tasks:
            return
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._logs.warning("callbacks_abandoned", count=len(tasks))

    async def _run(self, payment: Payment) -> None:
        try:
            await self._deliver(payment)
        except Exception as error:
            self._logs.error(
                "callback_error",
                request_id=payment.request_id,
                payment_id=payment.payment_id,
                error_type=type(error).__name__,
            )

    async def _deliver(self, payment: Payment) -> None:
        settings = self._settings
        delay_ms = self._rng.uniform(settings.callback_delay_min_ms, settings.callback_delay_max_ms)
        lost = occurs(settings.callback_loss_rate, self._rng)
        duplicated = occurs(settings.duplicate_rate, self._rng)

        await self._sleep(delay_ms / 1000)

        if lost:
            self._logs.warning(
                "callback_lost", request_id=payment.request_id, payment_id=payment.payment_id
            )
            return

        status = payment_status(payment.payment_id, settings.failure_rate)
        body = json.dumps(
            {
                "payment_id": payment.payment_id,
                "status": status,
                "amount": payment.amount,
                "request_id": payment.request_id,
            },
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            SIGNATURE_HEADER: sign(body, settings.callback_secret),
        }

        await self._send(payment, status, body, headers, duplicate=False)
        if duplicated:
            await self._send(payment, status, body, headers, duplicate=True)

    async def _send(
        self,
        payment: Payment,
        status: str,
        body: bytes,
        headers: dict[str, str],
        *,
        duplicate: bool,
    ) -> None:
        details = {"payment_id": payment.payment_id, "status": status, "duplicate": duplicate}
        try:
            async with self._sending:
                response = await self._client.post(
                    self._settings.callback_url, content=body, headers=headers
                )
        except httpx.HTTPError as error:
            self._logs.warning(
                "callback_failed",
                request_id=payment.request_id,
                **details,
                error_type=type(error).__name__,
            )
            return

        if response.is_success:
            self._logs.info(
                "callback_sent",
                request_id=payment.request_id,
                **details,
                status_code=response.status_code,
            )
        else:
            self._logs.warning(
                "callback_failed",
                request_id=payment.request_id,
                **details,
                status_code=response.status_code,
            )
