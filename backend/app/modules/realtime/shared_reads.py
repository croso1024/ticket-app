"""讓同時到達的請求共用一次讀取。"""

import asyncio
from collections.abc import Awaitable, Callable


class SharedReads[Key, Value]:
    """同一個 key 同時最多執行一次讀取，並只共用「請求到達之後才開始」的讀取。

    開賣或服務恢復時，所有觀看者會同時取得座位狀態，每次讀取都要處理所有座位。

    不可加入已經開始的讀取：客戶端先建立即時連線再取得座位狀態，若得到連線之前的內容，
    就會漏掉兩者之間的事件，要等到下一則訊息才會發現並重新取得。
    """

    def __init__(self, read: Callable[[Key], Awaitable[Value]]) -> None:
        self._read = read
        self._running: dict[Key, asyncio.Task[Value]] = {}
        # 尚未開始，可以加入
        self._waiting: dict[Key, asyncio.Task[Value]] = {}

    async def get(self, key: Key) -> Value:
        task = self._waiting.get(key)
        if task is None:
            task = asyncio.create_task(self._run(key, after=self._running.get(key)))
            self._waiting[key] = task
        # 其中一個請求被取消時，不影響共用同一次讀取的其他請求
        return await asyncio.shield(task)

    async def _run(self, key: Key, after: asyncio.Task[Value] | None) -> Value:
        if after is not None:
            await asyncio.wait([after])
        task = self._waiting.pop(key)
        self._running[key] = task
        try:
            return await self._read(key)
        finally:
            del self._running[key]
