"""以真正的伺服器與 WebSocket 客戶端測試即時連線。"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.api.__main__ import SERVER_OPTIONS, create_listener
from app.modules.realtime.hub import SeatEventHub
from tests.support.accounts import Account
from tests.support.api import RunningApi


@asynccontextmanager
async def serving(api: RunningApi) -> AsyncIterator[str]:
    """讓已啟動的 API 接受真正的連線，使用正式的伺服器設定。回傳 `ws://主機:port`。"""
    server = uvicorn.Server(uvicorn.Config(api.app, lifespan="off", **SERVER_OPTIONS))
    api.app.state.test_server = server
    listener = create_listener("127.0.0.1", 0)
    port = listener.getsockname()[1]
    task = asyncio.create_task(server.serve(sockets=[listener]))
    async with asyncio.timeout(10):
        while not server.started:  # noqa: ASYNC110 - 沒有可等待的事件
            await asyncio.sleep(0.01)
    try:
        yield f"ws://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


def server_connections(api: RunningApi) -> list[Any]:
    """以 `serving` 啟動後，uvicorn 目前的連線。用來確認傳送緩衝的大小。"""
    return list(api.app.state.test_server.server_state.connections)


def hub_of(api: RunningApi) -> SeatEventHub:
    return api.app.state.seat_event_hub


@asynccontextmanager
async def open_stream(
    server: str,
    account: Account | None,
    event_id: object = None,
    *,
    path: str | None = None,
    **options: Any,
) -> AsyncIterator[ClientConnection]:
    """連線到活動的座位事件，或以 `path` 指定 /api/v1 之後的路徑。"""
    headers = {}
    if account is not None:
        headers["Cookie"] = f"session={account.client.cookies['session']}"
    url = f"{server}/api/v1{path or f'/events/{event_id}/seats/stream'}"
    async with connect(url, additional_headers=headers, proxy=None, **options) as connection:
        yield connection


async def receive(connection: ClientConnection, kind: str, *, limit_seconds: float = 10) -> dict:
    """下一則指定種類的訊息，略過其他種類。"""
    async with asyncio.timeout(limit_seconds):
        while True:
            message = json.loads(await connection.recv())
            if message["type"] == kind:
                return message


async def wait_for_close(connection: ClientConnection, *, limit_seconds: float = 10) -> int:
    """略過其餘的訊息，直到伺服器關閉連線，回傳關閉代碼。"""
    async with asyncio.timeout(limit_seconds):
        while True:
            try:
                await connection.recv()
            except ConnectionClosed as closed:
                assert closed.rcvd is not None, "連線中斷，沒有收到關閉代碼"
                return closed.rcvd.code


@dataclass
class StrictViewer:
    """依 DESIGN.md「即時座位圖」的規則維持座位狀態，但不容許伺服器漏送。

    前端發現漏事件時會自行重新取得，因此會掩蓋後端的錯誤。這裡只有重新連線與收到 `resync` 時
    才重新取得，其餘情況出現空隙即失敗。
    """

    account: Account
    event_id: int
    seq: int = 0
    seats: dict[int, tuple[int, str]] = field(default_factory=dict)
    messages: int = 0
    snapshots: int = 0

    async def watch(self, connection: ClientConnection) -> None:
        """持續套用訊息，直到連線結束或被取消。"""
        await self._load_snapshot()
        while True:
            message = json.loads(await connection.recv())
            match message["type"]:
                case "seats":
                    self._apply(message)
                case "heartbeat":
                    # 送出前的事件都已送達，因此不可能更新
                    assert message["seq"] <= self.seq, "heartbeat 的序號較新，代表漏了事件"
                case "resync":
                    await self._load_snapshot()

    async def _load_snapshot(self) -> None:
        response = await self.account.client.get(f"/events/{self.event_id}/seats/status")
        assert response.status_code == 200, response.text
        snapshot = response.json()
        self.snapshots += 1
        self.seq = snapshot["seq"]
        self._merge(snapshot["seats"])

    def _apply(self, message: dict[str, Any]) -> None:
        self.messages += 1
        assert message["from_seq"] <= message["to_seq"]
        if message["to_seq"] <= self.seq:
            return
        assert message["from_seq"] <= self.seq + 1, f"{self.seq} 之後收到 {message['from_seq']}"
        self.seq = message["to_seq"]
        self._merge(message["changes"])

    def _merge(self, changes: list[dict[str, Any]]) -> None:
        for change in changes:
            current = self.seats.get(change["seat_id"])
            if current is None or change["version"] > current[0]:
                self.seats[change["seat_id"]] = (change["version"], change["status"])
