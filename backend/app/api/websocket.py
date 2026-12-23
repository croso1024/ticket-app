"""即時連線的關閉代碼（docs/API.md「WebSocket」）。"""

from enum import IntEnum

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from app.core.errors import ErrorCode


class CloseCode(IntEnum):
    """前端依此決定是否重連，既有的代碼不可改變意義。"""

    # 標準的代碼：違反規則、伺服器發生錯誤
    POLICY_VIOLATION = 1008
    INTERNAL_ERROR = 1011
    TRY_AGAIN_LATER = 1013
    UNAUTHENTICATED = 4401
    NOT_FOUND = 4404


# 連線中斷，沒有收到關閉代碼
CLOSED_WITHOUT_CODE = 1006

_CLOSE_CODES = {
    ErrorCode.UNAUTHENTICATED: CloseCode.UNAUTHENTICATED,
    ErrorCode.NOT_FOUND: CloseCode.NOT_FOUND,
}


async def close_with_error(websocket: WebSocket, error: ErrorCode) -> None:
    """先接受再關閉。直接拒絕握手時，瀏覽器讀不到原因，前端會不斷重連。"""
    await accept_and_close(websocket, _CLOSE_CODES.get(error, CloseCode.POLICY_VIOLATION))


async def accept_and_close(websocket: WebSocket, code: CloseCode) -> None:
    if websocket.application_state is WebSocketState.CONNECTING:
        await accept(websocket)
    await websocket.close(code)


async def accept(websocket: WebSocket) -> None:
    """客戶端在握手期間離開時丟出 WebSocketDisconnect。

    Starlette 只在連線建立後才轉換，握手期間會直接丟出 OSError，無法與其他錯誤區分。
    """
    try:
        await websocket.accept()
    except OSError as error:
        raise WebSocketDisconnect(CLOSED_WITHOUT_CODE) from error
