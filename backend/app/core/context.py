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


_current: ContextVar[RequestContext | None] = ContextVar("request_context", default=None)


def current_context() -> RequestContext | None:
    return _current.get()


@contextmanager
def bind_context(context: RequestContext) -> Iterator[RequestContext]:
    """在區塊內的所有日誌都帶上此編號。

    背景工作沿用建立該工作的請求編號（M13）：
    `bind_context(RequestContext(request_id=job.request_id))`
    """
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)
