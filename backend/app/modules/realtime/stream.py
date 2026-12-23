"""一條即時連線：將訂閱的訊息送給客戶端，直到任一方結束。"""

import asyncio

from starlette.websockets import WebSocket, WebSocketDisconnect

from app.api.websocket import CloseCode
from app.core.logs import ServiceLogger
from app.modules.realtime.channel import Subscription, SubscriptionClosedError, encode

# 客戶端超過 15 秒沒有收到訊息就會自行重連（R6），因此這麼久仍送不出一則訊息的連線已沒有用處
SEND_TIMEOUT_SECONDS = 30.0
# 客戶端不需傳送任何內容。持續傳送會占用 API 的 CPU
MAX_RECEIVED_MESSAGES = 100


async def relay(websocket: WebSocket, subscription: Subscription, logs: ServiceLogger) -> None:
    sending = asyncio.create_task(_send_messages(websocket, subscription))
    # 必須持續接收，才能得知客戶端已離開
    receiving = asyncio.create_task(_ignore_messages(websocket))
    tasks = (sending, receiving)
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    for error in results:
        if isinstance(error, TimeoutError):
            logs.info("stream_client_stalled", event_id=subscription.channel.event_id)
        elif isinstance(error, Exception):
            raise error


async def _send_messages(websocket: WebSocket, subscription: Subscription) -> None:
    # 立即送出一則，前端以此作為比較延遲的基準，不需等待下一次的 heartbeat
    await _send(websocket, encode(subscription.channel.heartbeat()))
    while True:
        try:
            message = await subscription.next_message()
        except SubscriptionClosedError as closed:
            await _close(websocket, closed.code)
            return
        await _send(websocket, message)


async def _send(websocket: WebSocket, message: str) -> None:
    # 客戶端來不及接收時，會在此等待。期間的訊息不會累積，見 Channel
    async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
        await websocket.send_text(message)


async def _close(websocket: WebSocket, code: CloseCode) -> None:
    # 緩衝已滿時，關閉同樣需要等待
    async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
        await websocket.close(code)


async def _ignore_messages(websocket: WebSocket) -> None:
    """收到的內容一律忽略，過多時中斷連線。"""
    for _ in range(MAX_RECEIVED_MESSAGES):
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1005))
    await _close(websocket, CloseCode.POLICY_VIOLATION)
