"""結束連線時，對方可能已停止接收，不可一直等待。"""

import asyncio
from types import SimpleNamespace

import pytest

from app.api.websocket import CloseCode
from app.modules.realtime import stream
from app.modules.realtime.channel import Channel


class StalledWebSocket:
    """能送出訊息，但關閉時緩衝已滿。"""

    async def send_text(self, _: str) -> None:
        pass

    async def close(self, _: int) -> None:
        await asyncio.Event().wait()

    async def receive(self) -> dict:
        await asyncio.Event().wait()
        raise AssertionError


@pytest.mark.parametrize("code", [CloseCode.UNAUTHENTICATED, CloseCode.NOT_FOUND])
async def test_closing_a_stalled_client_gives_up(monkeypatch, code):
    monkeypatch.setattr(stream, "SEND_TIMEOUT_SECONDS", 0.05)
    channel = Channel(event_id=7, position=0, backlog=3)
    subscription = channel.subscribe(b"token")
    events = []
    logs = SimpleNamespace(info=lambda event, **_: events.append(event))
    channel.close(code)
    async with asyncio.timeout(2):
        await stream.relay(StalledWebSocket(), subscription, logs)  # type: ignore[arg-type]
    assert events == ["stream_client_stalled"]
