"""測試共用的替身。"""

import asyncio
from collections.abc import Sequence

import httpx

from app.callbacks import CallbackDispatcher
from app.config import Settings
from app.logs import LogRecord


class RecordingWriter:
    """取代資料庫的日誌寫入端，可模擬失敗或卡住。"""

    def __init__(
        self, *, error: Exception | None = None, gate: asyncio.Event | None = None
    ) -> None:
        self.batches: list[list[LogRecord]] = []
        self.error = error
        self.gate = gate
        self.closed = False
        self.written = asyncio.Event()

    @property
    def records(self) -> list[LogRecord]:
        return [record for batch in self.batches for record in batch]

    async def write(self, records: Sequence[LogRecord]) -> None:
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        self.batches.append(list(records))
        self.written.set()

    async def close(self) -> None:
        self.closed = True


class CallbackReceiver:
    """取代平台的回呼端點，保存實際收到的 bytes 與標頭。"""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status_code = 200
        self.error: Exception | None = None

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status_code, json={})

    @property
    def bodies(self) -> list[bytes]:
        return [request.content for request in self.requests]


class FakeSleep:
    """記錄要求的秒數。關閉時立即返回，開啟 hold 後等到 release 才返回。"""

    def __init__(self) -> None:
        self.seconds: list[float] = []
        self._released = asyncio.Event()
        self._released.set()

    def hold(self) -> None:
        self._released.clear()

    def release(self) -> None:
        self._released.set()

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)
        await self._released.wait()


def make_settings(**overrides) -> Settings:
    values = {
        "callback_url": "http://gateway/api/v1/payments/callback",
        "callback_secret": "test-secret",
        "duplicate_rate": 0,
    }
    return Settings(**(values | overrides))


async def wait_until_idle(dispatcher: CallbackDispatcher) -> None:
    async with asyncio.timeout(5):
        while dispatcher.pending:  # noqa: ASYNC110 - 只在測試使用，task 結束時沒有可等待的通知
            await asyncio.sleep(0)
