"""接收匯入的檔案。

由端點自行解析，不使用 FastAPI 的 `UploadFile` 參數：後者會將上傳途中的斷線視為 400，
內建的大小限制則在授權之前就回覆，且不是共同的錯誤格式。
"""

import hashlib
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, get_args

from fastapi import Request
from starlette.datastructures import FormData, UploadFile
from starlette.types import Message

from app.core.errors import AppError, ErrorCode, field_error
from app.modules.seat_import.models import DEFAULT_MODE, FileFormat, ImportMode

MAX_FILE_BYTES = 20 * 1024 * 1024
# 整個請求的上限，包含 multipart 的標頭與其他欄位。檔案本身的大小於收完後精確檢查
MAX_BODY_BYTES = MAX_FILE_BYTES + 64 * 1024
CHUNK_BYTES = 1024 * 1024
MAX_FILE_NAME_LENGTH = 255
# 每個 API 程序同時處理的上傳數。每個上傳約占數 MB 的記憶體，寫入時也占用一條資料庫連線，
# 沒有上限時，大量同時上傳會讓 API 超過記憶體上限，並讓下單等不到連線
MAX_CONCURRENT_UPLOADS = 8

_FIELDS = frozenset({"file", "mode"})

# 端點自行讀取內容，因此需另外說明格式
UPLOAD_DOCUMENTATION: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": "副檔名為 .csv 或 .json，上限 20MB、100,000 列",
                        },
                        "mode": {
                            "type": "string",
                            "enum": list(get_args(ImportMode)),
                            "default": DEFAULT_MODE,
                        },
                    },
                }
            }
        },
    }
}


@dataclass(frozen=True, slots=True)
class Upload:
    file_name: str
    file_format: FileFormat
    content_hash: bytes
    mode: ImportMode
    _file: UploadFile

    async def chunks(self) -> AsyncIterator[bytes]:
        """分段讀取，不將整個檔案載入記憶體。"""
        await self._file.seek(0)
        while chunk := await self._file.read(CHUNK_BYTES):
            yield chunk


_active_uploads = 0


@asynccontextmanager
async def receive_upload(request: Request) -> AsyncIterator[Upload]:
    """接收並檢查整個檔案。超過 1MB 的內容暫存於容器內的檔案，離開區塊時刪除。

    同時處理的數量已達上限時，在接收之前就回覆 service_unavailable，不排隊等待。
    """
    global _active_uploads
    if _active_uploads >= MAX_CONCURRENT_UPLOADS:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE, message="目前上傳的人數較多，請稍後再試")
    _active_uploads += 1
    try:
        form = await _receive_form(request)
        try:
            yield await _check_form(form)
        finally:
            await form.close()
    finally:
        _active_uploads -= 1


async def _receive_form(request: Request) -> FormData:
    length = request.headers.get("Content-Length", "")
    if length.isdecimal() and int(length[:20]) > MAX_BODY_BYTES:
        raise _file_too_large()
    received = 0

    async def receive() -> Message:
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > MAX_BODY_BYTES:
            raise _file_too_large()
        return message

    # 欄位數的上限只是避免濫用，未定義的欄位由 _check_form 回報
    return await Request(request.scope, receive).form(max_files=2, max_fields=10)


async def _check_form(form: FormData) -> Upload:
    for name in form:
        if name not in _FIELDS:
            raise field_error(name[:100], "沒有這個欄位")
        if len(form.getlist(name)) > 1:
            raise field_error(name, "只能提供一次")
    file = form.get("file")
    if file is None:
        raise field_error("file", "此欄位為必填")
    if not isinstance(file, UploadFile):
        raise field_error("file", "必須是檔案")
    mode = _check_mode(form.get("mode", DEFAULT_MODE))
    file_name, file_format = _check_file_name(file.filename or "")
    if file.size is None or file.size > MAX_FILE_BYTES:
        raise _file_too_large()

    digest = hashlib.sha256()
    while chunk := await file.read(CHUNK_BYTES):
        digest.update(chunk)
    return Upload(file_name, file_format, digest.digest(), mode, file)


def _check_mode(value: object) -> ImportMode:
    for mode in get_args(ImportMode):
        if value == mode:
            return mode
    raise field_error("mode", f"必須是 {' 或 '.join(get_args(ImportMode))} 其中之一")


def _check_file_name(value: str) -> tuple[str, FileFormat]:
    # 部分瀏覽器會附上路徑。只供顯示，不用於存取檔案
    name = PurePosixPath(value.replace("\\", "/")).name.strip()
    has_invalid_character = any(unicodedata.category(c) in ("Cc", "Cs") for c in name)
    if has_invalid_character or len(name) > MAX_FILE_NAME_LENGTH:
        raise field_error("file", f"檔名不可包含控制字元，且最多 {MAX_FILE_NAME_LENGTH} 個字元")
    suffix = PurePosixPath(name).suffix.lower().removeprefix(".")
    for file_format in get_args(FileFormat):
        if suffix == file_format:
            return name, file_format
    raise field_error("file", "副檔名必須是 .csv 或 .json")


def _file_too_large() -> AppError:
    return AppError(ErrorCode.FILE_TOO_LARGE, details={"max_bytes": MAX_FILE_BYTES})
