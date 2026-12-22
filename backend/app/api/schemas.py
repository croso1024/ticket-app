"""請求內容共用的規則。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pydantic.functional_validators import AfterValidator
from pydantic_core import PydanticCustomError

BIGINT_MAX = 2**63 - 1


class RequestBody(BaseModel):
    """未定義的欄位視為錯誤，避免拼錯欄位名稱卻以為已生效。"""

    model_config = ConfigDict(extra="forbid")


def _reject_control_characters(value: str) -> str:
    # PostgreSQL 的 text 不接受 NUL，其餘控制字元對使用者也沒有意義。換行與 tab 可出現在描述中
    if any(ord(character) < 32 and character not in "\n\r\t" for character in value):
        raise PydanticCustomError("control_characters", "不可包含控制字元")
    return value


# 前後的空白一律移除
Text = Annotated[
    str, StringConstraints(strip_whitespace=True), AfterValidator(_reject_control_characters)
]

ResourceId = Annotated[int, Field(ge=1, le=BIGINT_MAX)]
