"""一條即時連線：將訂閱的訊息送給客戶端，直到任一方結束。"""

import asyncio

from starlette.websockets import WebSocket, WebSocketDisconnect

from app.core.logs import ServiceLogger
from app.modules.realtime.channel import Subscription, SubscriptionClosedError

# 客戶端超過 15 秒沒有收到訊息就會自行重連（R6），因此這麼久仍送不出一則訊息的連線已沒有用處
SEND_TIMEOUT_SECONDS = 30.0


async def relay(websocket: WebSocket, subscription: Subscription, logs: ServiceLogger) -> None:
    sending = asyncio.create_task(_send_messages(websocket, subscription, logs))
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
        if isinstance(error, Exception):
            raise error


async def _send_messages(
    websocket: WebSocket, subscription: Subscription, logs: ServiceLogger
) -> None:
    try:
        while True:
            message = await subscription.next_message()
            # 客戶端來不及接收時，會在此等待。期間的訊息不會累積，見 Channel
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await websocket.send_text(message)
    except SubscriptionClosedError as closed:
        await websocket.close(closed.code)
    except TimeoutError:
        logs.info("stream_client_stalled", event_id=subscription.channel.event_id)
    except WebSocketDisconnect:
        pass


async def _ignore_messages(websocket: WebSocket) -> None:
    """客戶端不需傳送任何內容，收到的一律忽略。"""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass
