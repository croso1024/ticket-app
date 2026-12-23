"""檢查點：在關鍵步驟之間定點注入故障（DESIGN.md「故障與時鐘的測試方式」）。

程式在關鍵位置呼叫 `await checkpoint(Checkpoint.X)`，預設不做任何事。只能由下列兩種方式啟用，
請求內容無法觸發：

- 跨程序：環境變數 `CHECKPOINT_KILL_AT=<名稱>`，程序到達時立即以 SIGKILL 終止自己。
- 同一程序內：測試以 `pause_at()` 讓到達的 task 停住，直到放行。
"""

import asyncio
import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum


class Checkpoint(StrEnum):
    """所有檢查點的名稱。新增時在此加一項，並於程式的對應位置呼叫 `checkpoint()`。"""

    # worker 已就緒，尚未開始輪詢
    WORKER_STARTED = "worker.started"
    # 登入時密碼已驗證，尚未建立憑證
    LOGIN_PASSWORD_VERIFIED = "auth.login.password_verified"
    # 修改使用者時已取得鎖，尚未確認操作者的身分
    USER_UPDATE_LOCKED = "admin.users.update.locked"
    # 建立活動的 transaction 已提交，尚未回應
    EVENT_CREATED = "events.create.committed"
    # 發布時已鎖定活動，尚未檢查狀態
    EVENT_PUBLISH_LOCKED = "events.publish.locked"
    # 修改活動時已鎖定活動，尚未檢查狀態與 version
    EVENT_UPDATE_LOCKED = "events.update.locked"
    # 刪除活動時已鎖定活動，尚未重新確認沒有訂單與匯入
    EVENT_DELETE_LOCKED = "events.delete.locked"
    # 下單時已取得 idempotency key 的鎖並確認沒有既有結果
    ORDER_KEY_LOCKED = "orders.create.key_locked"
    # 下單時已鎖定座位，尚未建立訂單
    ORDER_SEATS_LOCKED = "orders.create.seats_locked"
    # 下單的 transaction 已提交，尚未回應
    ORDER_CREATED = "orders.create.committed"
    # 取消時已鎖定訂單，尚未檢查狀態
    ORDER_CANCEL_LOCKED = "orders.cancel.locked"
    # 付款已提交，尚未呼叫金流服務
    PAYMENT_CREATED = "payments.create.committed"
    # 處理付款結果時已鎖定訂單與付款，尚未變更
    PAYMENT_RESULT_LOCKED = "payments.result.locked"
    # worker 已領取待查詢的付款並提交，尚未呼叫金流服務
    PAYMENT_QUERY_CLAIMED = "payments.query.claimed"
    # 金流服務已完成退款，尚未記錄
    REFUND_COMPLETED = "payments.refund.completed"
    # worker 已列出逾時的訂單，尚未鎖定
    ORDER_EXPIRY_LISTED = "orders.expire.listed"
    # worker 已鎖定逾時的訂單，尚未釋放座位
    ORDER_EXPIRY_LOCKED = "orders.expire.locked"
    # 建立匯入 job 時已鎖定活動，尚未判斷重複檔案與進行中的匯入
    IMPORT_CREATE_LOCKED = "imports.create.locked"
    # worker 已取得匯入 job 的鎖，尚未確認 job 仍未完成
    IMPORT_RUN_LOCKED = "imports.run.locked"
    # worker 已寫入一批座位，尚未提交
    IMPORT_BATCH_WRITTEN = "imports.run.batch_written"
    # 座位與 job 的結果已提交，尚未放開 job 的鎖
    IMPORT_COMMITTED = "imports.run.committed"
    # worker 已取得匯出 job 的鎖，尚未確認 job 仍未完成
    EXPORT_RUN_LOCKED = "exports.run.locked"
    # worker 已讀取一批訂單並寫入暫存檔，尚未讀取下一批
    EXPORT_BATCH_WRITTEN = "exports.run.batch_written"
    # worker 已提交檔案的一段，尚未提交下一段或 job 的結果
    EXPORT_CHUNK_COMMITTED = "exports.run.chunk_committed"
    # job 的結果已提交，尚未放開 job 的鎖
    EXPORT_COMMITTED = "exports.run.committed"
    # worker 已替一批座位事件編號，尚未提交
    SEAT_EVENTS_NUMBERED = "realtime.numbering.numbered"


class PauseGate:
    """控制停在檢查點的 task。"""

    def __init__(self, limit: int | None) -> None:
        self._remaining = limit
        self._arrivals = 0
        self._arrived = asyncio.Event()
        self._released = asyncio.Event()

    async def reached(
        self,
        count: int = 1,
        *,
        timeout: float = 10.0,  # noqa: ASYNC109 - 測試用的上限
    ) -> None:
        """等到有 `count` 個 task 停在檢查點。"""
        async with asyncio.timeout(timeout):
            while self._arrivals < count:
                self._arrived.clear()
                await self._arrived.wait()

    def release(self) -> None:
        self._released.set()

    async def pass_through(self) -> None:
        if self._remaining is not None:
            if self._remaining == 0:
                return
            self._remaining -= 1
        self._arrivals += 1
        self._arrived.set()
        await self._released.wait()


_kill_at: Checkpoint | None = None
_gates: dict[Checkpoint, PauseGate] = {}


async def checkpoint(name: Checkpoint) -> None:
    if name is _kill_at:
        _kill_current_process()
    gate = _gates.get(name)
    if gate is not None:
        await gate.pass_through()


def kill_at(name: Checkpoint | None) -> None:
    """程序啟動時依環境變數設定。None 代表停用。"""
    global _kill_at
    _kill_at = name


@contextmanager
def pause_at(name: Checkpoint, *, limit: int | None = 1) -> Iterator[PauseGate]:
    """讓到達檢查點的 task 停住。`limit` 為最多停住幾個，其餘直接通過；None 代表全部停住。

    離開區塊時一律放行，避免測試失敗後留下停住的 task。
    """
    if name in _gates:
        raise RuntimeError(f"檢查點 {name} 已經在使用中")
    gate = PauseGate(limit)
    _gates[name] = gate
    try:
        yield gate
    finally:
        del _gates[name]
        gate.release()


def _kill_current_process() -> None:
    # 不可攔截，不執行 finally、atexit 與連線關閉，等同 kill -9
    os.kill(os.getpid(), signal.SIGKILL)
    # 容器內 PID 1 會忽略自己送出的 SIGKILL，此時直接結束程序，同樣不執行清理
    os._exit(128 + signal.SIGKILL)
