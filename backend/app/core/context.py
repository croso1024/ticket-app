"""目前請求（或背景工作）的編號，供日誌自動帶上。"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(slots=True)
class RequestContext:
    """處理過程中可補上欄位，請求結束時由存取日誌一併記錄。"""

    request_id: str | None = None
    # M13：金流回呼以付款請求的編號作為 parent_request_id
    parent_request_id: str | None = None
    user_id: int | None = None
    error_code: str | None = None
    # 上傳或下載檔案，所需時間取決於使用者的網路，因此不計入延遲的指標
    is_file_transfer: bool = False


_FAILED_CONTEXT = "__request_context__"

_current: ContextVar[RequestContext | None] = ContextVar("request_context", default=None)


def current_context() -> RequestContext | None:
    return _current.get()


def current_request_id() -> str:
    """寫入資料時記錄的請求編號，供背景工作沿用（M13）。只能在處理請求時呼叫。"""
    context = _current.get()
    if context is None or context.request_id is None:
        raise RuntimeError("目前沒有正在處理的請求")
    return context.request_id


def mark_file_transfer() -> None:
    """由上傳與下載檔案的端點在開始傳送之前呼叫。"""
    context = _current.get()
    if context is not None:
        context.is_file_transfer = True


def get_failed_context(error: Exception) -> RequestContext | None:
    """例外發生時的 context。離開 `bind_context` 的區塊後才記錄例外時，仍能得知屬於哪一筆工作。"""
    return getattr(error, _FAILED_CONTEXT, None)


@contextmanager
def bind_context(context: RequestContext) -> Iterator[RequestContext]:
    """在區塊內的所有日誌都帶上此編號。

    背景工作沿用建立該工作的請求編號（M13）：
    `bind_context(RequestContext(request_id=job.request_id))`
    """
    token = _current.set(context)
    try:
        yield context
    except Exception as error:
        # 只保留最內層的 context，也就是例外發生時正在處理的工作
        if get_failed_context(error) is None:
            setattr(error, _FAILED_CONTEXT, context)
        raise
    finally:
        _current.reset(token)
