"""匯出 job 的資料格式（docs/API.md「匯出 job」）。"""

from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel
from pydantic_core import PydanticCustomError

from app.api.schemas import RequestBody

ExportStatus = Literal["pending", "running", "succeeded", "failed"]
ExportFailureReason = Literal["internal_error"]

DEFAULT_TIMEZONE = "Asia/Taipei"
# localtime 的內容依執行的主機而定，寫在表頭也沒有意義
_TIMEZONES = frozenset(available_timezones() - {"localtime"})


def _check_timezone(value: str) -> str:
    if value not in _TIMEZONES:
        raise PydanticCustomError("timezone", "必須是 IANA 時區名稱，例如 Asia/Taipei")
    return value


class CreateExportRequest(RequestBody):
    timezone: Annotated[str, AfterValidator(_check_timezone)] = DEFAULT_TIMEZONE


class ExportJob(BaseModel):
    id: int
    event_id: int
    timezone: str
    status: ExportStatus
    # 開始執行前為 None
    total_rows: int | None
    processed_rows: int
    failure_reason: ExportFailureReason | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # 完成前為 None
    expires_at: datetime | None


class ExportJobList(BaseModel):
    items: list[ExportJob]
    next_cursor: str | None
