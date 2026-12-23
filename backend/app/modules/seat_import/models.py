"""匯入 job 的資料格式（docs/API.md「匯入 job」）。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

FileFormat = Literal["csv", "json"]
ImportMode = Literal["all_or_nothing", "skip_invalid"]
ImportStatus = Literal["pending", "running", "succeeded", "failed"]
ImportPhase = Literal["validating", "writing"]
ErrorReason = Literal[
    "missing_field", "invalid_value", "unknown_zone", "duplicate_in_file", "existing_seat"
]
FailureReason = Literal["invalid_file", "too_many_rows", "invalid_rows", "internal_error"]

DEFAULT_MODE: ImportMode = "all_or_nothing"


class ImportRowError(BaseModel):
    row: int
    reason: ErrorReason
    message: str


class ImportJobSummary(BaseModel):
    id: int
    event_id: int
    file_name: str
    mode: ImportMode
    status: ImportStatus
    phase: ImportPhase | None
    # 解析完成前為 None
    total_rows: int | None
    processed_rows: int
    imported_count: int
    error_count: int
    failure_reason: FailureReason | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ImportJob(ImportJobSummary):
    # 依列號排序的前 100 筆（I11）
    errors: list[ImportRowError]


class ImportJobList(BaseModel):
    items: list[ImportJobSummary]
    next_cursor: str | None
