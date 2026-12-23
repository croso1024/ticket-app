"""所有請求共用的處理：request_id、存取日誌、每秒指標、未預期的錯誤。"""

import asyncio
import re
import time
import uuid
from collections.abc import Callable
from contextlib import suppress

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from app.api.responses import error_response
from app.api.websocket import CloseCode
from app.core.context import RequestContext, bind_context
from app.core.database import describe_unavailable, is_database_unavailable
from app.core.errors import ErrorCode
from app.core.logs import ServiceLogger, format_exception
from app.modules.monitoring.collector import MetricsCollector

REQUEST_ID_HEADER = "X-Request-ID"

_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class RequestContextMiddleware:
    """位於最外層，讓包含 500 在內的所有回應都帶有 request_id 並留下存取日誌。

    request_id 由 Gateway 產生，並覆寫客戶端傳入的值。沒有經過 Gateway（例如測試）時才自行產生。
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        get_logs: Callable[[], ServiceLogger],
        get_metrics: Callable[[], MetricsCollector],
        unlogged_paths: frozenset[str],
    ) -> None:
        self._app = app
        # 以下元件在應用程式啟動時才建立，因此以函式取得
        self._get_logs = get_logs
        self._get_metrics = get_metrics
        # 也不計入指標
        self._unlogged_paths = unlogged_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self._app(scope, receive, send)
            return
        received_id = Headers(scope=scope).get(REQUEST_ID_HEADER, "")
        request_id = received_id if _REQUEST_ID.fullmatch(received_id) else uuid.uuid4().hex
        with bind_context(RequestContext(request_id=request_id)) as context:
            if scope["type"] == "http":
                await self._handle_http(scope, receive, send, context)
            else:
                await self._handle_websocket(scope, receive, send, context)

    async def _handle_websocket(
        self, scope: Scope, receive: Receive, send: Send, context: RequestContext
    ) -> None:
        """於連線結束時記錄一筆日誌。`close_code` 為先關閉的一方所用的代碼。"""
        logs = self._get_logs()
        started = time.perf_counter()
        is_accepted = False
        close_code: int | None = None

        async def observe_receive() -> Message:
            nonlocal close_code
            message = await receive()
            if message["type"] == "websocket.disconnect" and close_code is None:
                close_code = message.get("code")
            return message

        async def observe_send(message: Message) -> None:
            nonlocal is_accepted, close_code
            await send(message)
            # 客戶端已離開時，送出會失敗，因此成功後才記錄
            if message["type"] == "websocket.accept":
                is_accepted = True
            elif message["type"] == "websocket.close" and close_code is None:
                close_code = message.get("code")

        try:
            await self._app(scope, observe_receive, observe_send)
        except WebSocketDisconnect as disconnected:
            # 客戶端隨時可能離開，包含握手期間。不是系統錯誤
            if close_code is None:
                close_code = disconnected.code
        except Exception as error:
            self._log_unhandled(logs, error)
            # 對方可能已經離開。前端收到此代碼會自動重連
            with suppress(Exception):
                await observe_send({"type": "websocket.close", "code": CloseCode.INTERNAL_ERROR})
        finally:
            logs.info(
                "websocket_closed",
                path=scope["path"],
                accepted=is_accepted,
                close_code=close_code,
                user_id=context.user_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

    async def _handle_http(
        self, scope: Scope, receive: Receive, send: Send, context: RequestContext
    ) -> None:
        logs = self._get_logs()
        started = time.perf_counter()
        status_code: int | None = None
        is_interrupted = False

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = context.request_id or ""
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self._app(scope, receive, send_with_headers)
        except ClientDisconnect:
            # 客戶端在內容傳完之前中斷，例如取消上傳。已沒有人能收到回應，也不是系統錯誤（M2）
            logs.info("client_disconnected")
        except Exception as error:
            code = self._log_unhandled(logs, error)
            if status_code is not None:
                # 已開始回應，無法再改為錯誤格式，只能讓伺服器中斷連線
                is_interrupted = True
                raise
            await error_response(code)(scope, receive, send_with_headers)
        except asyncio.CancelledError:
            # 停止服務時，超過等待上限的請求會被取消
            if status_code is None:
                response = error_response(ErrorCode.SERVICE_UNAVAILABLE)
                await response(scope, receive, send_with_headers)
            else:
                is_interrupted = True
            raise
        finally:
            if scope["path"] not in self._unlogged_paths:
                duration_ms = (time.perf_counter() - started) * 1000
                self._log_access(logs, scope, context, status_code, duration_ms)
                self._count_request(context, status_code, duration_ms, is_interrupted)

    def _count_request(
        self,
        context: RequestContext,
        status_code: int | None,
        duration_ms: float,
        is_interrupted: bool,
    ) -> None:
        """`is_interrupted` 代表開始回應後才發生系統錯誤，此時狀態碼仍是成功。"""
        # 沒有狀態碼代表客戶端先離開，所需時間由客戶端決定
        has_latency = status_code is not None and not context.is_file_transfer
        self._get_metrics().record_request(
            is_error=is_interrupted or (status_code is not None and status_code >= 500),
            duration_ms=duration_ms if has_latency else None,
        )

    @staticmethod
    def _log_unhandled(logs: ServiceLogger, error: Exception) -> ErrorCode:
        if is_database_unavailable(error):
            logs.error("database_unavailable", error_type=describe_unavailable(error))
            return ErrorCode.SERVICE_UNAVAILABLE
        logs.error(
            "unhandled_exception",
            error_type=type(error).__name__,
            traceback=format_exception(error),
        )
        return ErrorCode.INTERNAL_ERROR

    @staticmethod
    def _log_access(
        logs: ServiceLogger,
        scope: Scope,
        context: RequestContext,
        status_code: int | None,
        duration_ms: float,
    ) -> None:
        # 沒有狀態碼代表在回應前就中斷
        log = logs.error if status_code is not None and status_code >= 500 else logs.info
        log(
            "http_request",
            method=scope["method"],
            path=scope["path"],
            status_code=status_code,
            error_code=context.error_code,
            user_id=context.user_id,
            duration_ms=round(duration_ms, 2),
        )
