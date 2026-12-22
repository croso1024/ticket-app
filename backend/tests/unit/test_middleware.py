"""以原始的 ASGI 訊息檢查無法由 HTTP client 觀察的情況。"""

import asyncio
import io
import json

import pytest

from app.api.middleware import RequestContextMiddleware
from app.core.logs import ServiceLogger

START = {"type": "http.response.start", "status": 200, "headers": []}


async def call(app) -> tuple[list[dict], list[dict], BaseException | None]:
    """回傳送出的訊息、日誌，以及傳到最外層的例外。"""
    stream, sent = io.StringIO(), []
    logs = ServiceLogger("api", None, stream=stream)
    middleware = RequestContextMiddleware(app, get_logs=lambda: logs, unlogged_paths=frozenset())
    raised = None

    async def send(message):
        sent.append(message)

    try:
        await middleware({"type": "http", "method": "GET", "path": "/x", "headers": []}, None, send)
    except (Exception, asyncio.CancelledError) as error:
        raised = error
    return sent, [json.loads(line) for line in stream.getvalue().splitlines()], raised


async def test_cancelled_request_gets_the_common_error_format():
    """停止服務時超過等待上限的請求會被取消，客戶端仍應得到可辨識的錯誤。"""

    async def app(scope, receive, send):
        raise asyncio.CancelledError

    sent, logs, raised = await call(app)
    assert isinstance(raised, asyncio.CancelledError)
    assert [message["type"] for message in sent] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 503
    assert json.loads(sent[1]["body"])["error"]["code"] == "service_unavailable"
    [access] = logs
    assert (access["level"], access["payload"]["status_code"]) == ("error", 503)


@pytest.mark.parametrize("failure", [RuntimeError(), asyncio.CancelledError()])
async def test_failure_after_the_response_started_is_not_answered_twice(failure):
    async def app(scope, receive, send):
        await send(START)
        raise failure

    sent, logs, raised = await call(app)
    assert raised is failure
    assert [message["type"] for message in sent] == ["http.response.start"]
    assert logs[-1]["event"] == "http_request"
