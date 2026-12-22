"""請求內容共用的規則。"""

import unicodedata
from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pydantic.functional_validators import AfterValidator, BeforeValidator
from pydantic_core import PydanticCustomError

BIGINT_MAX = 2**63 - 1
INTEGER_MAX = 2**31 - 1
MIN_YEAR = 2000
MAX_YEAR = 2100


class RequestBody(BaseModel):
    """未定義的欄位視為錯誤，避免拼錯欄位名稱卻以為已生效。"""

    model_config = ConfigDict(extra="forbid")


def _reject_control_characters(value: str) -> str:
    return _check_characters(value, allowed="")


def _reject_control_characters_except_line_breaks(value: str) -> str:
    return _check_characters(value, allowed="\n\r\t")


def _check_characters(value: str, *, allowed: str) -> str:
    # PostgreSQL 的 text 不接受 NUL，其餘控制字元對使用者也沒有意義
    if any(unicodedata.category(c) == "Cc" and c not in allowed for c in value):
        raise PydanticCustomError("control_characters", "不可包含控制字元")
    return value


# 文字前後的空白一律移除
Line = Annotated[
    str, StringConstraints(strip_whitespace=True), AfterValidator(_reject_control_characters)
]
MultilineText = Annotated[
    str,
    StringConstraints(strip_whitespace=True),
    AfterValidator(_reject_control_characters_except_line_breaks),
]


def _parse_timestamp(value: object) -> datetime:
    # pydantic 也接受 Unix 時間與沒有時區的內容，容易誤用，因此自行解析
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        raise PydanticCustomError(
            "timestamp", "必須是包含時區的 ISO 8601 時間，例如 2026-12-24T04:00:00Z"
        )
    if not MIN_YEAR <= parsed.year <= MAX_YEAR:
        raise PydanticCustomError("timestamp_range", "年份超出範圍")
    return parsed.astimezone(UTC)


Timestamp = Annotated[datetime, BeforeValidator(_parse_timestamp)]

ResourceId = Annotated[int, Field(ge=1, le=BIGINT_MAX)]
# 只接受 JSON 的整數，不接受 "1"、1.0 與 true
StrictInteger = Annotated[int, Field(strict=True)]
