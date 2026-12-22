"""下單的 idempotency key：相同的 key 只處理一次，重送時回傳第一次的結果（B16～B19）。"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.errors import AppError, ErrorCode
from app.modules.orders.models import Order, OrderContent

REPLAYED_HEADER = "Idempotency-Replayed"

# 結果會保存的業務失敗（B17）。其他失敗視為沒有處理過，可用相同的 key 重試
SAVED_FAILURES = frozenset(
    {
        ErrorCode.SALE_NOT_OPEN,
        ErrorCode.PURCHASE_LIMIT_EXCEEDED,
        ErrorCode.SEATS_UNAVAILABLE,
    }
)


@dataclass(frozen=True, slots=True)
class IdempotencyKey:
    user_id: int
    key: str
    content_hash: bytes


async def lock(connection: AsyncConnection, key: IdempotencyKey) -> None:
    """取得此 key 的鎖直到 transaction 結束。其他請求正在處理時立即失敗，不等待（B16）。

    程序被終止時，連線中斷後鎖自動釋放（B19）。
    """
    acquired = await connection.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:name, 0))"),
        {"name": f"idempotency:{key.user_id}:{key.key}"},
    )
    if not acquired:
        raise AppError(ErrorCode.IDEMPOTENCY_IN_PROGRESS)


async def find_saved_order(connection: AsyncConnection, key: IdempotencyKey) -> Order | None:
    """第一次的結果。沒有處理過時回傳 None；第一次失敗時丟出相同的錯誤。

    必須在 `lock` 之後以另一個敘述執行。同一個敘述的快照可能早於第一次請求的提交，會看不到其結果。
    """
    result = await connection.execute(
        text("""
            SELECT content_hash, error_code, response, clock_timestamp() AS server_time
            FROM idempotency_keys WHERE user_id = :user_id AND key = :key
        """),
        {"user_id": key.user_id, "key": key.key},
    )
    saved = result.one_or_none()
    if saved is None:
        return None
    if saved.content_hash != key.content_hash:
        raise AppError(ErrorCode.IDEMPOTENCY_KEY_REUSED)
    if saved.error_code is not None:
        raise AppError(
            ErrorCode.from_code(saved.error_code),
            details=saved.response,
            headers={REPLAYED_HEADER: "true"},
        )
    return _order(saved.response, saved.server_time)


async def save_order(connection: AsyncConnection, key: IdempotencyKey, order: Order) -> None:
    # 目前時間不保存，重送時使用當下的時間，否則前端會以為鎖位時間重新開始計算（B24）
    content = order.model_dump(mode="json", exclude={"server_time"})
    await _save(connection, key, content, order_id=order.id)


async def save_failure(connection: AsyncConnection, key: IdempotencyKey, error: AppError) -> None:
    await _save(connection, key, error.details, error_code=error.code.code)


async def _save(
    connection: AsyncConnection,
    key: IdempotencyKey,
    response: dict[str, Any],
    *,
    order_id: int | None = None,
    error_code: str | None = None,
) -> None:
    await connection.execute(
        text("""
            INSERT INTO idempotency_keys
                (user_id, key, content_hash, order_id, error_code, response)
            VALUES
                (:user_id, :key, :content_hash, :order_id, :error_code, CAST(:response AS jsonb))
        """),
        {
            "user_id": key.user_id,
            "key": key.key,
            "content_hash": key.content_hash,
            "order_id": order_id,
            "error_code": error_code,
            "response": json.dumps(response),
        },
    )


def _order(content: dict[str, Any], server_time: datetime) -> Order:
    return Order(**OrderContent.model_validate(content).model_dump(), server_time=server_time)
