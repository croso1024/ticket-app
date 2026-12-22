"""測試共用的替身。"""

import asyncio
from collections.abc import Sequence

from app.logs import LogRecord


class RecordingWriter:
    """取代資料庫的日誌寫入端，可模擬失敗或卡住。"""

    def __init__(
        self, *, error: Exception | None = None, gate: asyncio.Event | None = None
    ) -> None:
        self.batches: list[list[LogRecord]] = []
        self.error = error
        self.gate = gate
        self.closed = False
        self.written = asyncio.Event()

    @property
    def records(self) -> list[LogRecord]:
        return [record for batch in self.batches for record in batch]

    async def write(self, records: Sequence[LogRecord]) -> None:
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        self.batches.append(list(records))
        self.written.set()

    async def close(self) -> None:
        self.closed = True
