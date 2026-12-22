"""程序在關鍵步驟之間被 kill -9 後，只啟動正常的程序就自行收斂（Q1.2、Q2.2）。"""

import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import asyncpg
import httpx
import pytest

from app.core.checkpoints import Checkpoint
from tests.support.accounts import Account, sign_in
from tests.support.events import create_published
from tests.support.orders import (
    cancel_order,
    let_hold_expire,
    place_order,
    request_order,
    snapshot,
)
from tests.support.payment_server import PaymentCall, PaymentServer, payment_server
from tests.support.payments import pay, request_payment, send_callback, start_payment
from tests.support.processes import (
    KILLED,
    ApiProcess,
    ManagedProcess,
    api_process,
    worker_process,
)
from tests.support.waiting import wait_until_equal

pytestmark = pytest.mark.usefixtures("consistent_data")

# 訂單、付款與座位的狀態。活動只有 2 個座位，全部屬於同一筆訂單
UNPAID = (["pending_payment"], [], ["held", "held"])
PROCESSING = (["payment_processing"], ["processing"], ["held", "held"])
PAID = (["paid"], ["succeeded"], ["sold", "sold"])


@pytest.fixture
def payments() -> Iterator[PaymentServer]:
    with payment_server() as server:
        yield server


@pytest.fixture
def environ(payments) -> dict[str, str]:
    """子程序的設定。縮短間隔，不等待預設的 10 秒。"""
    return {
        "PAYMENT_SERVICE_URL": payments.url,
        "PAYMENT_QUERY_INTERVAL_SECONDS": "0.5",
        "WORKER_POLL_INTERVAL_SECONDS": "0.1",
    }


@pytest.fixture
async def buyer(api) -> Account:
    return await sign_in(api)


@pytest.fixture
async def event(api, buyer):
    return await create_published(api, buyer, seats=2)


@asynccontextmanager
async def connect(process: ApiProcess, account: Account) -> AsyncIterator[Account]:
    """以相同的登入憑證連線到子程序的 API。"""
    cookies = {"session": account.client.cookies["session"]}
    async with httpx.AsyncClient(base_url=process.base_url, cookies=cookies) as client:
        yield Account(account.user, client)


async def confirm_killed(process: ManagedProcess, sql: asyncpg.Connection) -> None:
    assert process.wait_for_exit() == KILLED
    # 正常停止時一定會輸出，沒有出現代表沒有執行任何清理
    assert "service_stopped" not in process.output

    async def open_transactions() -> int:
        return await sql.fetchval("""
            SELECT count(*) FROM pg_stat_activity
            WHERE datname = current_database() AND state LIKE 'idle in transaction%'
        """)

    # 資料庫發現連線中斷後，才會撤銷 transaction 並放開鎖
    await wait_until_equal(open_transactions, 0)


async def statuses(sql: asyncpg.Connection) -> tuple[list[str], ...]:
    async def read(table: str) -> list[str]:
        return [row["status"] for row in await sql.fetch(f"SELECT status FROM {table} ORDER BY id")]

    return await read("orders"), await read("payments"), await read("seats")


async def seat_changes(sql: asyncpg.Connection) -> Counter[str]:
    rows = await sql.fetch("SELECT status FROM seat_events")
    return Counter(row["status"] for row in rows)


async def locked_rows(sql: asyncpg.Connection, table: str) -> int:
    """被鎖定過、之後沒有任何變更提交的資料列。

    程序在提交前被終止時，資料與從未執行時相同，無法得知停在哪裡。但鎖記錄於資料列的 `xmax`，
    transaction 撤銷後仍會保留，可用來證明終止時已取得鎖。
    """
    return await sql.fetchval(f"SELECT count(*) FROM {table} WHERE xmax <> 0")


# API 被終止


async def test_order_killed_before_commit_leaves_nothing(
    api, sql, database_url, environ, buyer, event
):
    """B19：座位、額度與 key 都不殘留，相同的 key 可重新下單。"""
    key = str(uuid.uuid4())
    before = await snapshot(sql)
    assert await locked_rows(sql, "seats") == 0
    with api_process(
        database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.ORDER_SEATS_LOCKED
    ) as process:
        async with connect(process, buyer) as remote:
            with pytest.raises(httpx.TransportError):
                await request_order(remote, event, key=key, quantity=2)
        await confirm_killed(process, sql)
    assert await locked_rows(sql, "seats") == 2
    assert await snapshot(sql) == before
    assert await sql.fetchval("SELECT count(*) FROM idempotency_keys") == 0

    with api_process(database_url, **environ) as process:
        async with connect(process, buyer) as remote:
            response = await request_order(remote, event, key=key, quantity=2)
    assert response.status_code == 201, response.text
    assert "Idempotency-Replayed" not in response.headers
    assert await statuses(sql) == UNPAID


async def test_order_killed_before_the_response_is_not_created_twice(
    api, sql, database_url, environ, buyer, event
):
    """Q1.2：訂單已建立，但使用者沒有收到回應。以相同的 key 重送時得到同一筆訂單。"""
    key = str(uuid.uuid4())
    with api_process(
        database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.ORDER_CREATED
    ) as process:
        async with connect(process, buyer) as remote:
            with pytest.raises(httpx.TransportError):
                await request_order(remote, event, key=key, quantity=2)
        await confirm_killed(process, sql)
    assert await statuses(sql) == UNPAID
    order_id = await sql.fetchval("SELECT id FROM orders")

    with api_process(database_url, **environ) as process:
        async with connect(process, buyer) as remote:
            response = await request_order(remote, event, key=key, quantity=2)
    assert response.status_code == 201, response.text
    assert response.headers["Idempotency-Replayed"] == "true"
    assert response.json()["id"] == order_id
    assert await statuses(sql) == UNPAID


async def test_payment_killed_before_calling_the_payment_service(
    api, sql, database_url, environ, payments, buyer, event
):
    """付款已提交，金流服務卻從未收到請求。由主動查詢取得結果（B21、B22）。"""
    order = await place_order(buyer, event, quantity=2)
    with api_process(
        database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.PAYMENT_CREATED
    ) as process:
        async with connect(process, buyer) as remote:
            with pytest.raises(httpx.TransportError):
                await request_payment(remote, order)
        await confirm_killed(process, sql)
    assert payments.calls == []
    assert await statuses(sql) == PROCESSING

    with worker_process("short", database_url, **environ) as worker:
        await wait_until_equal(lambda: statuses(sql), PAID)
        assert worker.terminate() == 0
    payment = await sql.fetchrow("SELECT id, request_id FROM payments")
    assert set(payments.calls) == {PaymentCall("get_result", payment["id"], payment["request_id"])}


async def test_callback_killed_halfway_is_replaced_by_a_query(
    api, sql, database_url, environ, payments, buyer, event
):
    """金流服務不重送回呼，因此沒有處理完的回呼由主動查詢補上（B21）。"""
    order = await place_order(buyer, event, quantity=2)
    with api_process(
        database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.PAYMENT_RESULT_LOCKED
    ) as process:
        async with connect(process, buyer) as remote:
            processing = await start_payment(remote, order)
            assert await locked_rows(sql, "payments") == 0
            with pytest.raises(httpx.TransportError):
                await send_callback(remote.client, processing)
        await confirm_killed(process, sql)
    assert await locked_rows(sql, "payments") == 1
    assert await statuses(sql) == PROCESSING
    assert [call.operation for call in payments.calls] == ["create_payment"]

    with worker_process("short", database_url, **environ) as worker:
        await wait_until_equal(lambda: statuses(sql), PAID)
        assert worker.terminate() == 0
    assert await seat_changes(sql) == {"held": 2, "sold": 2}
    assert {call.operation for call in payments.calls} == {"create_payment", "get_result"}


# worker 被終止


async def test_expiry_killed_halfway_is_taken_over(api, sql, database_url, environ, buyer, event):
    """Q2.2：第一個 worker 已鎖定訂單但尚未釋放，由另一個 worker 重新處理，只釋放一次。"""
    await let_hold_expire(sql, await place_order(buyer, event, quantity=2))
    assert await locked_rows(sql, "orders") == 0
    with worker_process(
        "short", database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.ORDER_EXPIRY_LOCKED
    ) as worker:
        await confirm_killed(worker, sql)
    assert await locked_rows(sql, "orders") == 1
    assert await statuses(sql) == UNPAID

    with worker_process("short", database_url, **environ) as worker:
        await wait_until_equal(lambda: statuses(sql), (["expired"], [], ["available", "available"]))
        assert worker.terminate() == 0
        # 重複釋放會被座位的張數檢查撤銷，資料仍然正確，只留下錯誤的日誌
        assert "worker_task_failed" not in worker.output
    assert await seat_changes(sql) == {"held": 2, "available": 2}


async def test_query_killed_after_claiming_is_claimed_again(
    api, sql, database_url, environ, payments, buyer, event
):
    """領取時已延後下次執行的時間，因此到了該時間才會重新領取。"""
    environ["PAYMENT_QUERY_INTERVAL_SECONDS"] = "2"
    await start_payment(buyer, await place_order(buyer, event, quantity=2))
    due_at = await sql.fetchval(
        "UPDATE payments SET next_attempt_at = now() RETURNING next_attempt_at"
    )
    with worker_process(
        "short", database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.PAYMENT_QUERY_CLAIMED
    ) as worker:
        await confirm_killed(worker, sql)
    assert payments.calls == []
    assert await statuses(sql) == PROCESSING
    next_attempt_at = await sql.fetchval("SELECT next_attempt_at FROM payments")
    assert next_attempt_at > due_at

    with worker_process("short", database_url, **environ) as worker:
        await wait_until_equal(lambda: statuses(sql), PAID)
        assert worker.terminate() == 0
    assert {call.operation for call in payments.calls} == {"get_result"}
    sold_at = await sql.fetchval("SELECT min(created_at) FROM seat_events WHERE status = 'sold'")
    assert sold_at >= next_attempt_at


async def test_refund_killed_before_recording_is_requested_again(
    api, sql, database_url, environ, payments, buyer, event
):
    """無法得知金流服務是否已退款，因此再呼叫一次。退款可重複呼叫，不會退兩次。"""
    order = await place_order(buyer, event, quantity=2)
    await pay(buyer, order)
    await cancel_order(buyer, order)
    with worker_process(
        "short", database_url, **environ, CHECKPOINT_KILL_AT=Checkpoint.REFUND_COMPLETED
    ) as worker:
        await confirm_killed(worker, sql)
    payment = await sql.fetchrow("SELECT id, request_id FROM payments")
    refund = PaymentCall("refund", payment["id"], payment["request_id"])
    assert payments.calls == [refund]
    released = ["available", "available"]
    assert await statuses(sql) == (["cancelled"], ["refund_pending"], released)

    # 退款的重試間隔由 10 秒開始，不可設定，因此直接改為已到時間
    await sql.execute("UPDATE payments SET next_attempt_at = now()")
    with worker_process("short", database_url, **environ) as worker:
        await wait_until_equal(lambda: statuses(sql), (["cancelled"], ["refunded"], released))
        assert worker.terminate() == 0
    assert payments.calls == [refund, refund]
    assert await sql.fetchval("SELECT refund_attempts FROM payments") == 2
