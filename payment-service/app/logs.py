"""結構化日誌：立即以 JSON 輸出到標準輸出，並批次寫入 service_logs。

資料庫只是附加的保存位置。無法連線、寫入失敗或緩衝已滿時捨棄，不影響付款功能。
"""

import asyncio
import json
import logging
import sys
import uuid
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TextIO

import asyncpg

SERVICE_NAME = "payment"

BUFFER_CAPACITY = 10_000
BATCH_SIZE = 500
FLUSH_INTERVAL_SECONDS = 1.0
WRITE_TIMEOUT_SECONDS = 5.0
CLOSE_TIMEOUT_SECONDS = 3.0

LogLevel = Literal["debug", "info", "warning", "error"]


@dataclass(frozen=True, slots=True)
class LogRecord:
    logged_at: datetime
    service: str
    instance_id: str
    request_id: str | None
    parent_request_id: str | None
    level: LogLevel
    event: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {
                "logged_at": self.logged_at.isoformat(),
                "service": self.service,
                "instance_id": self.instance_id,
                "request_id": self.request_id,
                "parent_request_id": self.parent_request_id,
                "level": self.level,
                "event": self.event,
                "payload": self.payload,
            }
        )


class LogWriter(Protocol):
    async def write(self, records: Sequence[LogRecord]) -> None: ...

    async def close(self) -> None: ...


class PostgresLogWriter:
    """以單一連線寫入。只使用 INSERT，因為資料庫帳號沒有其他權限。"""

    _INSERT = """
        INSERT INTO service_logs
            (logged_at, service, instance_id, request_id, parent_request_id, level, event, payload)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
    """

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._connection: asyncpg.Connection | None = None

    async def write(self, records: Sequence[LogRecord]) -> None:
        if self._connection is None or self._connection.is_closed():
            self._connection = await asyncpg.connect(self._database_url)
        rows = [
            (
                record.logged_at,
                record.service,
                record.instance_id,
                record.request_id,
                record.parent_request_id,
                record.level,
                record.event,
                json.dumps(record.payload),
            )
            for record in records
        ]
        try:
            await self._connection.executemany(self._INSERT, rows)
        except BaseException:
            # 逾時或中斷後連線狀態不明，下次重新連線
            self._connection.terminate()
            self._connection = None
            raise

    async def close(self) -> None:
        if self._connection is not None:
            self._connection.terminate()
            self._connection = None


class ServiceLogger:
    def __init__(
        self,
        writer: LogWriter | None,
        *,
        stream: TextIO | None = None,
        capacity: int = BUFFER_CAPACITY,
        batch_size: int = BATCH_SIZE,
        flush_interval: float = FLUSH_INTERVAL_SECONDS,
        write_timeout: float = WRITE_TIMEOUT_SECONDS,
    ) -> None:
        self.instance_id = uuid.uuid4().hex
        self._writer = writer
        self._stream = stream if stream is not None else sys.stdout
        self._capacity = capacity
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._write_timeout = write_timeout
        self._buffer: deque[LogRecord] = deque()
        self._dropped = 0
        self._database_available = True
        self._wake = asyncio.Event()
        self._stopping = asyncio.Event()
        self._flush_task: asyncio.Task[None] | None = None

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    @property
    def dropped(self) -> int:
        """尚未回報的捨棄筆數。"""
        return self._dropped

    def info(self, event: str, *, request_id: str | None = None, **payload: Any) -> None:
        self._log("info", event, request_id, payload)

    def warning(self, event: str, *, request_id: str | None = None, **payload: Any) -> None:
        self._log("warning", event, request_id, payload)

    def error(self, event: str, *, request_id: str | None = None, **payload: Any) -> None:
        self._log("error", event, request_id, payload)

    def _log(
        self, level: LogLevel, event: str, request_id: str | None, payload: dict[str, Any]
    ) -> None:
        record = self._emit(level, event, request_id, payload)
        if self._writer is None:
            return
        if len(self._buffer) >= self._capacity:
            self._dropped += 1
            return
        self._buffer.append(record)
        if len(self._buffer) >= self._batch_size:
            self._wake.set()

    def _emit(
        self, level: LogLevel, event: str, request_id: str | None, payload: dict[str, Any]
    ) -> LogRecord:
        record = LogRecord(
            logged_at=datetime.now(UTC),
            service=SERVICE_NAME,
            instance_id=self.instance_id,
            request_id=_without_nul(request_id),
            # 本服務沿用付款請求的編號，沒有上層請求（M13）
            parent_request_id=None,
            level=level,
            event=event,
            payload={key: _without_nul(value) for key, value in payload.items()},
        )
        self._stream.write(record.to_json() + "\n")
        self._stream.flush()
        return record

    def start(self) -> None:
        if self._writer is not None:
            self._flush_task = asyncio.create_task(self._flush_periodically())

    async def close(self) -> None:
        """寫入剩餘的日誌後停止，最多等待 CLOSE_TIMEOUT_SECONDS。"""
        self._stopping.set()
        self._wake.set()
        if self._flush_task is not None:
            try:
                await asyncio.wait_for(self._flush_task, CLOSE_TIMEOUT_SECONDS)
            except TimeoutError:
                self._emit("warning", "log_flush_timed_out", None, {})
        if self._writer is not None:
            await self._writer.close()

    async def _flush_periodically(self) -> None:
        while not self._stopping.is_set():
            await _wait(self._wake, self._flush_interval)
            self._wake.clear()
            if not await self.flush():
                await _wait(self._stopping, self._flush_interval)
        await self.flush()

    async def flush(self) -> bool:
        """寫入目前緩衝的日誌。失敗時捨棄該批並回傳 False。"""
        if self._writer is None:
            return True
        while self._buffer:
            count = min(len(self._buffer), self._batch_size)
            batch = [self._buffer.popleft() for _ in range(count)]
            try:
                async with asyncio.timeout(self._write_timeout):
                    await self._writer.write(batch)
            except Exception as error:
                self._dropped += len(batch)
                if self._database_available:
                    self._database_available = False
                    # 例外訊息可能包含連線字串，只記錄類型與 SQLSTATE
                    self._emit(
                        "error",
                        "log_database_unavailable",
                        None,
                        {
                            "error_type": type(error).__name__,
                            "sqlstate": getattr(error, "sqlstate", None),
                        },
                    )
                return False
            self._database_available = True
            if self._dropped:
                dropped, self._dropped = self._dropped, 0
                self.warning("log_records_dropped", count=dropped)
        return True


class ServiceLogHandler(logging.Handler):
    """將 uvicorn 等套件的日誌轉為相同格式。"""

    def __init__(self, logs: ServiceLogger) -> None:
        super().__init__()
        self._logs = logs
        self._formatter = logging.Formatter()

    def emit(self, record: logging.LogRecord) -> None:
        payload = {"logger": record.name, "message": record.getMessage()}
        if record.exc_info:
            payload["traceback"] = self._formatter.formatException(record.exc_info)
        if record.levelno >= logging.ERROR:
            self._logs.error("library_log", **payload)
        elif record.levelno >= logging.WARNING:
            self._logs.warning("library_log", **payload)
        else:
            self._logs.info("library_log", **payload)


def _without_nul(value: Any) -> Any:
    # PostgreSQL 的 text 與 jsonb 不接受 NUL，一筆就會讓整批寫入失敗
    return value.replace("\x00", "\ufffd") if isinstance(value, str) else value


async def _wait(event: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(event.wait(), seconds)
    except TimeoutError:
        pass
