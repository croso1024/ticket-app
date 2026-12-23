"""系統管理的資料格式（docs/API.md「系統管理」）。"""

from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, Field, model_validator
from pydantic_core import PydanticCustomError

from app.api.schemas import RequestBody
from app.modules.auth.roles import Role

# 沒有提供的欄位為 None。型別不含 None，因此明確傳入 null 時視為錯誤
_OMITTED: Any = Field(default_factory=lambda: None)


class ManagedUser(BaseModel):
    id: int
    email: str
    role: Role
    is_active: bool
    created_at: datetime


class ManagedUserList(BaseModel):
    items: list[ManagedUser]
    next_cursor: str | None


class UpdateUserRequest(RequestBody):
    """只包含要修改的欄位，至少一個。"""

    role: Role = _OMITTED
    # 只接受 JSON 的布林值，不接受 "false" 或 0
    is_active: Annotated[bool, Field(strict=True)] = _OMITTED

    @model_validator(mode="after")
    def _has_changes(self) -> Self:
        if not self.model_fields_set:
            raise PydanticCustomError("no_changes", "至少需要一個要修改的欄位")
        return self


class LogEntry(BaseModel):
    # 寫入日誌的服務的本機時間
    logged_at: datetime
    service: str
    instance_id: str
    request_id: str | None
    parent_request_id: str | None
    level: str
    event: str
    payload: dict[str, Any]


class LogList(BaseModel):
    items: list[LogEntry]
    next_cursor: str | None
