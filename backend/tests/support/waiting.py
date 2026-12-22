"""等待其他程序完成工作。"""

import asyncio
from collections.abc import Awaitable, Callable


async def wait_until_equal[Value](
    read: Callable[[], Awaitable[Value]], expected: Value, *, limit_seconds: float = 15.0
) -> None:
    """重複讀取，直到結果為 `expected`。超過上限時失敗，並列出最後一次的結果。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_seconds
    while (actual := await read()) != expected:
        assert loop.time() < deadline, f"等待 {limit_seconds} 秒後仍為 {actual}，預期 {expected}"
        await asyncio.sleep(0.02)
