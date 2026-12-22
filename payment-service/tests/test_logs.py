import asyncio
import io
import json
import logging

import pytest

from app.logs import PostgresLogWriter, ServiceLogger, ServiceLogHandler
from tests.support import RecordingWriter


def make_logs(writer, **options) -> tuple[ServiceLogger, io.StringIO]:
    stream = io.StringIO()
    return ServiceLogger(writer, stream=stream, **options), stream


def lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


async def test_record_is_written_to_stdout_and_database():
    writer = RecordingWriter()
    logs, stream = make_logs(writer)
    logs.info("payment_accepted", request_id="req-1", payment_id=9001)
    await logs.flush()

    [line] = lines(stream)
    [record] = writer.records
    assert set(line) == {
        "logged_at",
        "service",
        "instance_id",
        "request_id",
        "parent_request_id",
        "level",
        "event",
        "payload",
    }
    assert line["service"] == record.service == "payment"
    assert line["request_id"] == record.request_id == "req-1"
    assert line["event"] == record.event == "payment_accepted"
    assert line["level"] == record.level == "info"
    assert line["payload"] == record.payload == {"payment_id": 9001}
    assert line["instance_id"] == record.instance_id == logs.instance_id
    assert record.logged_at.utcoffset() is not None


async def test_only_stdout_when_database_is_not_configured():
    logs, stream = make_logs(None)
    logs.start()
    logs.info("payment_accepted")
    await logs.close()
    assert len(lines(stream)) == 1
    assert logs.buffered == 0


async def test_records_are_written_in_batches():
    writer = RecordingWriter()
    logs, _ = make_logs(writer, batch_size=10)
    for number in range(25):
        logs.info("event", number=number)
    await logs.flush()
    assert [len(batch) for batch in writer.batches] == [10, 10, 5]
    assert [record.payload["number"] for record in writer.records] == list(range(25))


async def test_buffer_is_bounded_and_drops_are_reported():
    writer = RecordingWriter()
    logs, stream = make_logs(writer, capacity=10)
    for number in range(25):
        logs.info("event", number=number)
    assert logs.buffered == 10
    assert logs.dropped == 15
    assert len(lines(stream)) == 25

    await logs.flush()
    assert writer.records[-1].event == "log_records_dropped"
    assert writer.records[-1].payload == {"count": 15}
    assert logs.dropped == 0


async def test_database_failure_is_reported_once_without_error_message():
    writer = RecordingWriter(error=OSError("postgresql://logger:db-password@db/ticket"))
    logs, stream = make_logs(writer)
    for _ in range(3):
        logs.info("event")
        assert await logs.flush() is False
    assert logs.dropped == 3
    reports = [line for line in lines(stream) if line["event"] == "log_database_unavailable"]
    assert [report["payload"]["error_type"] for report in reports] == ["OSError"]
    assert "db-password" not in stream.getvalue()


async def test_writing_resumes_after_database_recovers():
    writer = RecordingWriter(error=OSError())
    logs, _ = make_logs(writer)
    logs.info("lost")
    await logs.flush()

    writer.error = None
    logs.info("saved")
    assert await logs.flush() is True
    assert [record.event for record in writer.records] == ["saved", "log_records_dropped"]


async def test_stuck_database_times_out():
    writer = RecordingWriter(gate=asyncio.Event())
    logs, stream = make_logs(writer, write_timeout=0.01)
    logs.info("event")
    assert await logs.flush() is False
    assert lines(stream)[-1]["payload"]["error_type"] == "TimeoutError"


async def test_background_flush_starts_when_batch_is_full():
    writer = RecordingWriter()
    logs, _ = make_logs(writer, batch_size=2, flush_interval=60)
    logs.start()
    logs.info("event")
    logs.info("event")
    async with asyncio.timeout(1):
        await writer.written.wait()
    await logs.close()


async def test_close_writes_remaining_records():
    writer = RecordingWriter()
    logs, _ = make_logs(writer, flush_interval=60)
    logs.start()
    logs.info("event")
    await logs.close()
    assert len(writer.records) == 1
    assert writer.closed


async def test_nul_characters_are_replaced():
    writer = RecordingWriter()
    logs, _ = make_logs(writer)
    logs.info("event", request_id="a\x00b", path="/\x00")
    await logs.flush()
    assert writer.records[0].request_id == "a\ufffdb"
    assert writer.records[0].payload == {"path": "/\ufffd"}


async def test_library_logs_use_the_same_format():
    logs, stream = make_logs(None)
    logger = logging.Logger("uvicorn.error")
    logger.addHandler(ServiceLogHandler(logs))
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("Exception in ASGI application")
    [line] = lines(stream)
    assert line["level"] == "error"
    assert line["event"] == "library_log"
    assert line["payload"]["logger"] == "uvicorn.error"
    assert "ValueError: boom" in line["payload"]["traceback"]


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://logger:db-password@127.0.0.1:1/ticket",
        "postgresql+asyncpg://logger:db-password@127.0.0.1:1/ticket",
        "not a url db-password",
    ],
)
async def test_real_writer_connection_failure_does_not_leak_url(database_url):
    logs, stream = make_logs(PostgresLogWriter(database_url))
    logs.info("event")
    assert await logs.flush() is False
    assert lines(stream)[-1]["event"] == "log_database_unavailable"
    assert "db-password" not in stream.getvalue()
