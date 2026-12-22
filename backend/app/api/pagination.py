"""列表的分頁（docs/API.md「格式」）。

以上一頁最後一筆的排序值接續，不使用頁碼，因此持續寫入時不會重複或遺漏。
"""

import base64
import hashlib
import json
from typing import Annotated, Any

from fastapi import Query

from app.core.errors import field_error

LimitParam = Annotated[int, Query(ge=1, le=100, description="每頁筆數")]
CursorParam = Annotated[
    str | None, Query(max_length=500, description="前一頁回傳的 `next_cursor`，第一頁不需提供")
]


def encode_cursor(position: list[Any], filters: dict[str, Any]) -> str:
    """`position` 為最後一筆的排序值，`filters` 為此列表的篩選與排序條件。"""
    content = json.dumps([position, _fingerprint(filters)], separators=(",", ":"))
    return base64.urlsafe_b64encode(content.encode()).decode().rstrip("=")


def decode_cursor(cursor: str, filters: dict[str, Any]) -> list[Any]:
    """還原排序值。內容不合法，或篩選條件與第一頁不同時回覆 validation_failed。"""
    try:
        padded = cursor.encode("ascii") + b"=" * (-len(cursor) % 4)
        position, fingerprint = json.loads(base64.b64decode(padded, altchars=b"-_", validate=True))
    except (ValueError, TypeError, RecursionError):
        raise field_error("cursor", "不是有效的 cursor") from None
    if not isinstance(position, list):
        raise field_error("cursor", "不是有效的 cursor")
    if fingerprint != _fingerprint(filters):
        raise field_error("cursor", "篩選與排序必須與第一頁相同")
    return position


def _fingerprint(filters: dict[str, Any]) -> str:
    content = json.dumps(filters, sort_keys=True, default=str)
    return hashlib.sha256(content.encode()).hexdigest()[:16]
