"""錯誤回應，以及將例外轉為共同的錯誤格式。"""

from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException

from app.core.context import current_context
from app.core.errors import AppError, ErrorCode


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None
    details: dict[str, Any]


class ErrorResponse(BaseModel):
    error: ErrorBody


def error_response(
    code: ErrorCode,
    *,
    message: str | None = None,
    details: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    status: int | None = None,
) -> JSONResponse:
    context = current_context()
    if context is not None:
        context.error_code = code.code
    body = ErrorBody(
        code=code.code,
        message=message if message is not None else code.message,
        request_id=context.request_id if context else None,
        details=details if details is not None else {},
    )
    return JSONResponse(
        ErrorResponse(error=body).model_dump(),
        status_code=status if status is not None else code.status,
        headers=dict(headers) if headers else None,
    )


def documented_errors(*codes: ErrorCode) -> dict[int | str, dict[str, Any]]:
    """端點的 `responses` 參數：在 OpenAPI 列出此端點特有的錯誤。"""
    by_status: dict[int, list[ErrorCode]] = {}
    for code in codes:
        by_status.setdefault(code.status, []).append(code)
    return {
        status: {
            "model": ErrorResponse,
            "description": "、".join(f"`{code.code}`：{code.message}" for code in group),
        }
        for status, group in by_status.items()
    }


def parse_body[Model: BaseModel](model: type[Model], raw: bytes) -> Model:
    """解析端點自行讀取的內容。錯誤格式與一般的請求內容相同。

    供必須先處理原始內容、之後才能解析的端點使用，例如金流回呼須先驗證簽章。
    """
    try:
        return model.model_validate_json(raw)
    except ValidationError as error:
        raise RequestValidationError(
            [{**item, "loc": ("body", *item["loc"])} for item in error.errors()]
        ) from None


def install_error_handlers(app: FastAPI) -> None:
    """未預期的例外由 RequestContextMiddleware 處理，才能帶上 request_id 並計入存取日誌。"""
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(HTTPException, _handle_http_exception)


async def _handle_app_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, AppError)
    return error_response(
        error.code, message=error.message, details=error.details, headers=error.headers
    )


async def _handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    # 不回傳使用者輸入的內容：可能是密碼，也可能含有無法編碼的字元
    fields = [
        {"field": _field_name(item["loc"]), "message": _field_message(item)}
        for item in error.errors()
    ]
    return error_response(ErrorCode.VALIDATION_FAILED, details={"fields": fields})


def _field_name(location: tuple[int | str, ...]) -> str:
    # 第一項是 body、path、query 等來源。JSON 格式錯誤時只有來源與位置，沒有欄位名稱
    source, *path = location
    names = [str(part) for part in path]
    if not names or (source == "body" and len(path) == 1 and isinstance(path[0], int)):
        return str(source)
    return ".".join(names)


# 使用者會看到的訊息使用繁體中文。未列出的類型沿用 pydantic 的英文訊息
_FIELD_MESSAGES = {
    "missing": "此欄位為必填",
    "extra_forbidden": "沒有這個欄位",
    "json_invalid": "JSON 格式錯誤",
    "string_type": "必須是文字",
    "string_unicode": "包含無法辨識的字元",
    "string_too_short": "至少需要 {min_length} 個字元",
    "string_too_long": "最多 {max_length} 個字元",
    "string_pattern_mismatch": "格式不正確",
    "bool_parsing": "必須是 true 或 false",
    "int_type": "必須是整數",
    "int_parsing": "必須是整數",
    "int_from_float": "必須是整數",
    "int_parsing_size": "數字超出範圍",
    "greater_than_equal": "不可小於 {ge}",
    "less_than_equal": "不可大於 {le}",
    "too_short": "至少需要 {min_length} 項",
    "too_long": "最多 {max_length} 項",
    "list_type": "必須是陣列",
    "literal_error": "必須是 {expected} 其中之一",
    "model_attributes_type": "必須是 JSON 物件",
}


def _field_message(item: Mapping[str, Any]) -> str:
    error_type = item["type"]
    # 長度限制若套用在自訂的檢查之後（例如 Line），pydantic 對文字也回報陣列使用的類型
    if error_type in ("too_short", "too_long") and isinstance(item.get("input"), str):
        error_type = f"string_{error_type}"
    template = _FIELD_MESSAGES.get(error_type)
    if template is None:
        return item["msg"]
    return template.format(**item.get("ctx", {}))


_FRAMEWORK_ERRORS = {
    400: ErrorCode.BAD_REQUEST,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


async def _handle_http_exception(_: Request, error: Exception) -> JSONResponse:
    """框架自行產生的錯誤，例如路徑不存在與方法不支援。"""
    assert isinstance(error, HTTPException)
    fallback = ErrorCode.INTERNAL_ERROR if error.status_code >= 500 else ErrorCode.BAD_REQUEST
    code = _FRAMEWORK_ERRORS.get(error.status_code, fallback)
    return error_response(code, headers=error.headers, status=error.status_code)
