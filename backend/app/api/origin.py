"""拒絕來自其他網站的請求與即時連線（A14）。"""

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.responses import error_response
from app.core.errors import ErrorCode


class OriginMiddleware:
    """憑證放在 cookie，瀏覽器會自動附上，因此在所有處理之前檢查來源。

    沒有 Origin 標頭時放行：瀏覽器跨站送出 POST 或建立 WebSocket 時一定會帶上，
    沒有的是金流回呼、壓測與測試工具。
    """

    def __init__(self, app: ASGIApp, *, allowed_origins: frozenset[str]) -> None:
        self._app = app
        self._allowed_origins = allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            origins = Headers(scope=scope).getlist("Origin")
            if any(origin.lower() not in self._allowed_origins for origin in origins):
                await self._reject(scope, receive, send)
                return
        await self._app(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            # 接受連線之前就關閉，伺服器會以 403 拒絕握手
            await receive()
            await send({"type": "websocket.close", "code": 1008, "reason": "不允許的來源"})
            return
        response = error_response(ErrorCode.FORBIDDEN, message="不允許來自此網站的請求")
        await response(scope, receive, send)
