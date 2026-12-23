"""以原始的 ASGI 訊息檢查無法由 HTTP client 觀察的情況。"""

import asyncio
import io
import json

import pytest
from starlette.requests import ClientDisconnect

from app.api.middleware import RequestContextMiddleware
from app.core.context import mark_file_transfer
from app.core.logs import ServiceLogger
from app.modules.monitoring.collector import MetricsCollector

START = {"type": "http.response.start", "status": 200, "headers": []}


async def call(
    app, *, path: str = "/x", metrics: MetricsCollector | None = None
) -> tuple[list[dict], list[dict], BaseException | None]:
    """回傳送出的訊息、日誌，以及傳到最外層的例外。"""
    collector = metrics or MetricsCollector()
    stream, sent = io.StringIO(), []
    logs = ServiceLogger("api", None, stream=stream)
    middleware = RequestContextMiddleware(
        app,
        get_logs=lambda: logs,
        get_metrics=lambda: collector,
        unlogged_paths=frozenset({"/unlogged"}),
    )
    raised = None

    async def send(message):
        sent.append(message)

    try:
        await middleware({"type": "http", "method": "GET", "path": path, "headers": []}, None, send)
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


async def test_client_disconnecting_during_upload_is_not_a_system_error():
    """已沒有人能收到回應。不可記為 500，否則使用者取消上傳會觸發系統錯誤率的告警（M2）。"""

    async def app(scope, receive, send):
        raise ClientDisconnect

    sent, logs, raised = await call(app)
    assert (sent, raised) == ([], None)
    assert [(log["event"], log["level"]) for log in logs] == [
        ("client_disconnected", "info"),
        ("http_request", "info"),
    ]
    assert logs[-1]["payload"]["status_code"] is None


# 每秒指標


def respond(status: int, *, failure: BaseException | None = None, is_file: bool = False):
    async def app(scope, receive, send):
        if is_file:
            mark_file_transfer()
        await send(START | {"status": status})
        if failure is not None:
            raise failure

    return app


def fail(failure: BaseException):
    async def app(scope, receive, send):
        raise failure

    return app


@pytest.mark.parametrize(
    ("app", "is_error", "has_latency"),
    [
        (respond(200), 0, 1),
        # 售完等正常的拒絕不是系統錯誤（M2）
        (respond(409), 0, 1),
        (respond(503), 1, 1),
        (fail(RuntimeError()), 1, 1),
        (fail(asyncio.CancelledError()), 1, 1),
        # 狀態碼是 200，但使用者沒有得到完整的回應
        (respond(200, failure=RuntimeError()), 1, 1),
        (respond(200, failure=asyncio.CancelledError()), 1, 1),
        # 客戶端先離開，所需時間由客戶端決定
        (fail(ClientDisconnect()), 0, 0),
        (respond(200, is_file=True), 0, 0),
        (respond(500, is_file=True), 1, 0),
    ],
)
async def test_requests_are_counted(app, is_error, has_latency):
    metrics = MetricsCollector()
    await call(app, metrics=metrics)
    taken = metrics.take_finished(include_current=True)
    assert sum(second.request_count for second in taken) == 1
    assert sum(second.error_count for second in taken) == is_error
    assert sum(sum(second.latency_buckets) for second in taken) == has_latency


async def test_health_checks_are_not_counted():
    metrics = MetricsCollector()
    await call(respond(200), path="/unlogged", metrics=metrics)
    assert sum(item.request_count for item in metrics.take_finished(include_current=True)) == 0
