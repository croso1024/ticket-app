"""活動是否有進行中的匯入，供其他模組在變更活動前確認（I1、I2）。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.errors import AppError, ErrorCode

SELECT_ACTIVE = """
    SELECT id FROM import_jobs
    WHERE event_id = :event_id AND status IN ('pending', 'running')
"""


async def ensure_no_active_import(connection: AsyncConnection, event_id: int) -> None:
    """有進行中的匯入時回覆 import_in_progress。

    必須先以 `lock_event` 鎖定活動，否則檢查之後仍可能建立新的匯入。
    """
    import_id = await connection.scalar(text(SELECT_ACTIVE), {"event_id": event_id})
    if import_id is not None:
        raise AppError(ErrorCode.IMPORT_IN_PROGRESS, details={"import_id": import_id})
