"""即時連線的關閉代碼（docs/API.md「WebSocket」）。"""

from enum import IntEnum

from starlette.websockets import WebSocket, WebSocketState

from app.core.errors import ErrorCode


class CloseCode(IntEnum):
    """前端依此決定是否重連，既有的代碼不可改變意義。"""

    # 標準的代碼：違反規則、伺服器發生錯誤
    POLICY_VIOLATION = 1008
    INTERNAL_ERROR = 1011
    UNAUTHENTICATED = 4401
    NOT_FOUND = 4404


_CLOSE_CODES = {
    ErrorCode.UNAUTHENTICATED: CloseCode.UNAUTHENTICATED,
    ErrorCode.NOT_FOUND: CloseCode.NOT_FOUND,
}


async def close_with_error(websocket: WebSocket, error: ErrorCode) -> None:
    """先接受再關閉。直接拒絕握手時，瀏覽器讀不到原因，前端會不斷重連。"""
    if websocket.application_state is WebSocketState.CONNECTING:
        await websocket.accept()
    await websocket.close(_CLOSE_CODES.get(error, CloseCode.POLICY_VIOLATION))
