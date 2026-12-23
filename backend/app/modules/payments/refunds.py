"""退款：由訂單的狀態轉換提出，背景工作執行（B20）。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def request_refund(connection: AsyncConnection, payment_id: int) -> None:
    """記錄需要退款。呼叫端必須已鎖定訂單，並確認尚未要求退款。"""
    await connection.execute(
        text("""
            UPDATE payments
            SET status = 'refund_pending', next_attempt_at = clock_timestamp(),
                refund_requested_at = clock_timestamp(),
                -- 需要退款代表付款已成功。尚無紀錄時，代表剛得知成功就因訂單逾時而退款（B2）
                succeeded_at = coalesce(succeeded_at, clock_timestamp())
            WHERE id = :id
        """),
        {"id": payment_id},
    )
