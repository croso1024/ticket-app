"""結構化日誌：立即以 JSON 輸出到標準輸出，並批次寫入 service_logs。

資料庫只是附加的保存位置。無法連線、寫入失敗或緩衝已滿時捨棄，不影響服務（M5）。
payment-service 為獨立部署的服務，有自己的一份實作；兩者的欄位必須與 service_logs 相同。
"""

import asyncio
import json
import logging
import math
import sys
import traceback
import uuid
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TextIO

import asyncpg
from pydantic import ValidationError
from sqlalchemy import exc

from app.core.context import current_context

BUFFER_CAPACITY = 20_000
BATCH_SIZE = 1_000
FLUSH_INTERVAL_SECONDS = 1.0
WRITE_TIMEOUT_SECONDS = 5.0
CLOSE_TIMEOUT_SECONDS = 3.0

LogLevel = Literal["debug", "info", "warning", "error"]
ServiceName = Literal["api", "worker"]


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
    """使用專用連線與 COPY 批次寫入，不占用業務的連線池。"""

    _COLUMNS = (
        "logged_at",
        "service",
        "instance_id",
        "request_id",
        "parent_request_id",
        "level",
        "event",
        "payload",
    )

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
            await self._connection.copy_records_to_table(
                "service_logs", records=rows, columns=self._COLUMNS
            )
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
    """未指定 request_id 時，自動使用目前請求的編號。"""

    def __init__(
        self,
        service: ServiceName,
        writer: LogWriter | None,
        *,
        stream: TextIO | None = None,
        capacity: int = BUFFER_CAPACITY,
        batch_size: int = BATCH_SIZE,
        flush_interval: float = FLUSH_INTERVAL_SECONDS,
        write_timeout: float = WRITE_TIMEOUT_SECONDS,
    ) -> None:
        # 副本以程序為單位，每次啟動產生新的識別碼
        self.instance_id = uuid.uuid4().hex
        self._service = service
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
        self._flushing = asyncio.Lock()
        self._flush_task: asyncio.Task[None] | None = None

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    @property
    def dropped(self) -> int:
        """尚未回報的捨棄筆數。"""
        return self._dropped

    def debug(self, event: str, **payload: Any) -> None:
        self._log("debug", event, payload)

    def info(self, event: str, **payload: Any) -> None:
        self._log("info", event, payload)

    def warning(self, event: str, **payload: Any) -> None:
        self._log("warning", event, payload)

    def error(self, event: str, **payload: Any) -> None:
        self._log("error", event, payload)

    def _log(self, level: LogLevel, event: str, payload: dict[str, Any]) -> None:
        record = self._emit(level, event, payload)
        if self._writer is None:
            return
        if len(self._buffer) >= self._capacity:
            self._dropped += 1
            return
        self._buffer.append(record)
        if len(self._buffer) >= self._batch_size:
            self._wake.set()

    def _emit(self, level: LogLevel, event: str, payload: dict[str, Any]) -> LogRecord:
        context = current_context()
        record = LogRecord(
            logged_at=datetime.now(UTC),
            service=self._service,
            instance_id=self.instance_id,
            request_id=_clean(context.request_id) if context else None,
            parent_request_id=_clean(context.parent_request_id) if context else None,
            level=level,
            event=event,
            payload=_clean(payload),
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
                self._emit("warning", "log_flush_timed_out", {})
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
        """寫入目前緩衝的日誌。失敗時捨棄該批並回傳 False。

        同時呼叫時依序執行：返回時，呼叫前已在緩衝的日誌都已處理完畢。
        """
        async with self._flushing:
            return await self._flush_buffer()

    async def _flush_buffer(self) -> bool:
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
    """將 uvicorn、SQLAlchemy 等套件的日誌轉為相同格式。"""

    def __init__(self, logs: ServiceLogger) -> None:
        super().__init__()
        self._logs = logs

    def emit(self, record: logging.LogRecord) -> None:
        payload = {"logger": record.name, "message": record.getMessage()}
        if record.exc_info and record.exc_info[1] is not None:
            payload["traceback"] = format_exception(record.exc_info[1])
        if record.levelno >= logging.ERROR:
            self._logs.error("library_log", **payload)
        elif record.levelno >= logging.WARNING:
            self._logs.warning("library_log", **payload)
        else:
            self._logs.info("library_log", **payload)


def format_exception(error: BaseException) -> str:
    """包含完整的 traceback 與造成此錯誤的例外，但省略其中的資料內容。

    PostgreSQL 違反限制時，DETAIL 會列出整列資料，可能包含密碼雜湊與個人資料；
    pydantic 驗證失敗的訊息則包含輸入值。
    """
    parts: list[str] = []
    current: BaseException | None = error
    while current is not None:
        location = "".join(traceback.format_tb(current.__traceback__))
        part = f"{location}{type(current).__name__}: {_describe(current)}"
        if isinstance(current, BaseExceptionGroup):
            part = "\n\n".join([part, *map(format_exception, current.exceptions)])
        parts.append(part)
        if current.__cause__ is not None or current.__suppress_context__:
            current = current.__cause__
        else:
            current = current.__context__
    return "\n\n".join(reversed(parts))


def _describe(error: BaseException) -> str:
    omitted = "（可能包含資料內容，已省略）"
    if isinstance(error, asyncpg.PostgresError):
        # 不使用 str(error)，其內容包含 DETAIL。沒有 message 代表是 asyncpg 檢查參數時的錯誤，
        # 內容包含參數的值
        described = f"[{error.sqlstate}] {error.message or omitted}"
        return f"{described}（{error.constraint_name}）" if error.constraint_name else described
    if isinstance(error, ValidationError):
        problems = error.errors(include_input=False, include_context=False, include_url=False)
        return "、".join(
            f"{'.'.join(map(str, item['loc']))}（{item['type']}）" for item in problems
        )
    # SQLAlchemy 將原始的錯誤訊息包在自己的例外中
    if isinstance(error, exc.StatementError) or type(error).__module__.startswith(
        "sqlalchemy.dialects."
    ):
        return omitted
    return str(error)


def _clean(value: Any) -> Any:
    """移除 PostgreSQL 的 text 與 jsonb 不接受的字元，否則一筆就會讓整批寫入失敗。"""
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_clean(str(key)): _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(item) for item in value]
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        # jsonb 不接受 NaN 與 Infinity
        return value if math.isfinite(value) else str(value)
    return _clean(str(value))


async def _wait(event: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(event.wait(), seconds)
    except TimeoutError:
        pass
