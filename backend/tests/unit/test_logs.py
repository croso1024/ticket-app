import asyncio
import io
import json
import logging

from pydantic import BaseModel, ValidationError

from app.core.context import RequestContext, bind_context
from app.core.logs import ServiceLogger, ServiceLogHandler, format_exception


class RecordingWriter:
    def __init__(self, *, error: Exception | None = None, stuck: bool = False) -> None:
        self.batches = []
        self.error = error
        self.stuck = stuck

    @property
    def records(self):
        return [record for batch in self.batches for record in batch]

    async def write(self, records):
        if self.stuck:
            await asyncio.Event().wait()
        if self.error is not None:
            raise self.error
        self.batches.append(list(records))

    async def close(self):
        pass


def make_logs(writer, **options):
    stream = io.StringIO()
    return ServiceLogger("api", writer, stream=stream, **options), stream


def lines(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


async def test_record_uses_request_id_of_current_context():
    writer = RecordingWriter()
    logs, stream = make_logs(writer)
    with bind_context(RequestContext(request_id="req-1", parent_request_id="req-0")):
        logs.info("order_created", order_id=7)
    logs.info("outside")
    await logs.flush()

    inside, outside = writer.records
    assert (inside.request_id, inside.parent_request_id) == ("req-1", "req-0")
    assert inside.payload == {"order_id": 7}
    assert (outside.request_id, outside.parent_request_id) == (None, None)
    # 標準輸出與資料庫的內容相同
    assert lines(stream) == [json.loads(record.to_json()) for record in writer.records]


async def test_records_are_written_in_batches():
    writer = RecordingWriter()
    logs, _ = make_logs(writer, batch_size=10)
    for number in range(25):
        logs.info("event", number=number)
    await logs.flush()
    assert [len(batch) for batch in writer.batches] == [10, 10, 5]


async def test_buffer_is_bounded_and_drops_are_reported():
    writer = RecordingWriter()
    logs, stream = make_logs(writer, capacity=10)
    for number in range(25):
        logs.info("event", number=number)
    assert (logs.buffered, logs.dropped) == (10, 15)
    # 標準輸出不受緩衝限制
    assert len(lines(stream)) == 25

    await logs.flush()
    assert writer.records[-1].event == "log_records_dropped"
    assert writer.records[-1].payload == {"count": 15}


async def test_database_failure_is_reported_once_and_does_not_raise():
    writer = RecordingWriter(error=ConnectionRefusedError("postgresql://user:db-password@db"))
    logs, stream = make_logs(writer)
    for _ in range(3):
        logs.info("event")
        assert await logs.flush() is False
    events = [line["event"] for line in lines(stream)]
    assert events.count("log_database_unavailable") == 1
    assert "db-password" not in stream.getvalue()

    writer.error = None
    logs.info("event")
    assert await logs.flush() is True
    assert writer.records[-1].payload == {"count": 3}


async def test_stuck_write_is_abandoned():
    logs, _ = make_logs(RecordingWriter(stuck=True), write_timeout=0.01)
    logs.info("event")
    async with asyncio.timeout(2):
        assert await logs.flush() is False
    assert (logs.buffered, logs.dropped) == (0, 1)


async def test_flush_waits_for_the_one_in_progress():
    """背景正在寫入時緩衝已清空，但資料還沒寫完，此時不可視為完成。"""
    writer = RecordingWriter()
    logs, _ = make_logs(writer)
    started, release = asyncio.Event(), asyncio.Event()
    write = writer.write

    async def slow_write(records):
        started.set()
        await release.wait()
        await write(records)

    writer.write = slow_write
    logs.info("event")
    first = asyncio.create_task(logs.flush())
    await started.wait()
    second = asyncio.create_task(logs.flush())
    await asyncio.sleep(0.01)
    assert not second.done()
    release.set()
    assert await second is True
    assert len(writer.records) == 1
    await first


async def test_close_does_not_wait_forever_for_a_stuck_database(monkeypatch):
    monkeypatch.setattr("app.core.logs.CLOSE_TIMEOUT_SECONDS", 0.05)
    logs, stream = make_logs(RecordingWriter(stuck=True))
    logs.start()
    logs.info("event")
    async with asyncio.timeout(2):
        await logs.close()
    assert lines(stream)[-1]["event"] == "log_flush_timed_out"


async def test_values_rejected_by_postgres_are_replaced():
    writer = RecordingWriter()
    logs, _ = make_logs(writer)
    logs.info("event", text="a\x00b\ud800", number=float("nan"), nested={"x": ["\x00"]}, other={1})
    await logs.flush()
    assert writer.records[0].payload == {
        "text": "a\ufffdb?",
        "number": "nan",
        "nested": {"x": ["\ufffd"]},
        "other": [1],
    }


def test_exception_format_includes_causes_and_groups():
    try:
        try:
            raise ValueError("原因")
        except ValueError as cause:
            raise ExceptionGroup("多個錯誤", [KeyError("甲"), OSError("乙")]) from cause
    except ExceptionGroup as error:
        formatted = format_exception(error)
    positions = [formatted.index(text) for text in ("ValueError: 原因", "多個錯誤", "甲", "乙")]
    assert positions == sorted(positions)
    assert "test_logs.py" in formatted


def test_library_logs_use_the_same_format():
    logs, stream = make_logs(None)
    logger = logging.Logger("sqlalchemy")
    logger.addHandler(ServiceLogHandler(logs))
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("失敗：%s", "原因")
    [line] = lines(stream)
    assert (line["level"], line["event"]) == ("error", "library_log")
    assert line["payload"]["message"] == "失敗：原因"
    assert "ValueError: boom" in line["payload"]["traceback"]


def test_validation_errors_do_not_reveal_the_input():
    """自行以 pydantic 驗證資料而失敗時，訊息預設包含輸入值，例如訂單中的 email。"""

    class Content(BaseModel):
        email: str
        items: list[int]

    # traceback 會列出失敗的那一行原始碼，因此輸入值不可直接寫在該行
    content = {"email": ["secret@example.com"], "items": [1, "secret-item"]}
    try:
        Content.model_validate(content)
    except ValidationError as error:
        described = format_exception(error)
    assert "secret" not in described
    assert "ValidationError" in described
    assert "email（string_type）" in described
    assert "items.1（int_parsing）" in described
