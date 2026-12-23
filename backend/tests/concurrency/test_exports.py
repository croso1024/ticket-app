"""匯出在同時操作、多個 worker 與程序被終止時的行為。"""

import asyncio
import contextlib
import threading
import time

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.reports import jobs
from app.modules.reports.jobs import CLEANUP_TASK_NAME, TASK_NAME
from app.modules.reports.workbook import ReportWorkbook
from app.modules.seat_import.jobs import TASK_NAME as IMPORT_TASK_NAME
from app.worker.runner import run_tasks
from app.worker.tasks import get_tasks
from tests.support.accounts import sign_in
from tests.support.api import warm_up
from tests.support.events import create_draft, create_published
from tests.support.exports import (
    add_orders,
    create_export,
    delete_export,
    download,
    get_export,
    request_deletion,
    request_export,
)
from tests.support.imports import create_import, csv_file, get_import, seat_rows
from tests.support.orders import cancel_order, place_order, seat_ids
from tests.support.payments import FakePaymentGateway, pay, use_gateway
from tests.support.processes import KILLED, worker_process
from tests.support.waiting import wait_until_equal
from tests.support.worker import run_task, running_worker

# 分成多批讀取
ORDER_COUNT = jobs.READ_BATCH_SIZE + 1000


@pytest.fixture
async def owner(api):
    return await sign_in(api)


@pytest.fixture
async def event(api, owner):
    return await create_published(api, owner, seats=8)


@pytest.fixture
async def workers(database_url):
    async with (
        running_worker(database_url) as first,
        running_worker(database_url) as second,
    ):
        yield first, second


async def held_locks(sql) -> int:
    return await sql.fetchval("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'advisory' AND granted
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
    """)


async def check_report(sql, owner, job) -> None:
    """包含所有訂單，不重複、不遺漏，且三個工作表互相吻合。"""
    report = await download(owner, job)
    report.check_totals()
    expected = [row["id"] for row in await sql.fetch("SELECT id FROM orders ORDER BY id")]
    assert list(report.orders) == expected


# 匯出途中訂單改變


async def test_sheets_agree_when_orders_change_during_the_export(
    api, sql, owner, event, workers, monkeypatch
):
    """已讀取的訂單取消後，座位立即賣給別人；尚未讀取的訂單則付款或取消。"""
    monkeypatch.setattr(jobs, "READ_BATCH_SIZE", 2)
    use_gateway(api, FakePaymentGateway())
    buyers = [await sign_in(api) for _ in range(5)]
    seats = await seat_ids(sql, event)
    orders = [
        await place_order(buyer, event, seats=[seat])
        for buyer, seat in zip(buyers[:4], seats, strict=False)
    ]
    for index in (0, 1, 2):
        await pay(buyers[index], orders[index])

    job = await create_export(owner, event)
    with pause_at(Checkpoint.EXPORT_BATCH_WRITTEN) as gate:
        running = asyncio.create_task(run_task(workers[0], TASK_NAME))
        await gate.reached()
        progress = await get_export(owner, job)
        assert (progress["status"], progress["processed_rows"], progress["total_rows"]) == (
            "running", 2, 4,
        )  # fmt: skip
        assert (await cancel_order(buyers[0], orders[0])).status_code == 200
        resold = await place_order(buyers[4], event, seats=[seats[0]])
        await pay(buyers[4], resold)
        assert (await cancel_order(buyers[2], orders[2])).status_code == 200
        await pay(buyers[3], orders[3])
        gate.release()
        assert await running

    report = await download(owner, job)
    report.check_totals()
    # 每筆訂單為讀取當時的狀態。轉賣的新訂單不列入，因此同一個座位只算賣出一次
    assert [order["訂單狀態"] for order in report.orders.values()] == [
        "已付款", "已付款", "已取消", "已付款",
    ]  # fmt: skip
    assert resold["id"] not in report.orders
    paid_seats = [
        order["座位"] for order in report.orders.values() if order["訂單狀態"] == "已付款"
    ]
    assert len(set(paid_seats)) == len(paid_seats) == 3


async def test_no_snapshot_is_held_between_batches(sql, owner, event, workers):
    """長時間的快照會讓失效的索引項目無法清除，配位因此變慢。"""
    await add_orders(sql, event, 3)
    await create_export(owner, event)
    for point in (Checkpoint.EXPORT_BATCH_WRITTEN, Checkpoint.EXPORT_CHUNK_COMMITTED):
        await sql.execute("""
            UPDATE export_jobs SET status = 'pending', finished_at = NULL, expires_at = NULL,
                                   file_size = NULL
        """)
        with pause_at(point) as gate:
            running = asyncio.create_task(run_task(workers[0], TASK_NAME))
            await gate.reached()
            sessions = await sql.fetch("""
                SELECT state, backend_xmin, backend_xid FROM pg_stat_activity
                WHERE datname = current_database() AND application_name = 'worker'
            """)
            assert sessions
            assert {tuple(row) for row in sessions} == {("idle", None, None)}
            gate.release()
            assert await running


async def test_event_is_deleted_during_the_export(api, sql, owner, workers):
    """只有沒有訂單的活動可以刪除。在每個可能的時間點刪除，worker 都必須正常結束。"""
    for point in (Checkpoint.EXPORT_RUN_LOCKED, Checkpoint.EXPORT_CHUNK_COMMITTED):
        draft = await create_draft(api, owner, seats=2)
        await create_export(owner, draft)
        with pause_at(point) as gate:
            running = asyncio.create_task(run_task(workers[0], TASK_NAME))
            await gate.reached()
            # 不可等待匯出結束
            async with asyncio.timeout(5):
                assert (await owner.client.delete(f"/events/{draft['id']}")).status_code == 204
            gate.release()
            await running
        assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 0
        assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0
    await wait_until_equal(lambda: held_locks(sql), 0)


async def test_event_is_deleted_while_the_file_is_generated(api, sql, owner, workers, monkeypatch):
    """已讀完訂單、尚未寫入分段。"""
    draft = await create_draft(api, owner, seats=2)
    await create_export(owner, draft)
    read_clock = jobs._read_clock

    async def delete_event(db):
        assert (await owner.client.delete(f"/events/{draft['id']}")).status_code == 204
        return await read_clock(db)

    monkeypatch.setattr(jobs, "_read_clock", delete_event)
    assert await run_task(workers[0], TASK_NAME)
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0
    assert not list(jobs.WORK_DIRECTORY.glob("*"))


# 匯出途中被使用者刪除


async def check_next_export(sql, owner, worker, job) -> None:
    """worker 可繼續執行下一個 job，且先前被刪除的沒有留下任何內容。"""
    while (await get_export(owner, job))["status"] != "succeeded":
        assert await run_task(worker, TASK_NAME)
    await check_report(sql, owner, job)
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 1
    assert await sql.fetchval("SELECT count(DISTINCT job_id) FROM export_chunks") == 1
    assert not list(jobs.WORK_DIRECTORY.glob("*"))
    await wait_until_equal(lambda: held_locks(sql), 0)


@pytest.mark.parametrize(
    ("point", "status", "has_chunks"),
    [
        (Checkpoint.EXPORT_RUN_LOCKED, "pending", False),
        (Checkpoint.EXPORT_BATCH_WRITTEN, "running", False),
        (Checkpoint.EXPORT_CHUNK_COMMITTED, "running", True),
        (Checkpoint.EXPORT_COMMITTED, "succeeded", True),
    ],
)
async def test_export_is_deleted_while_a_worker_executes_it(
    sql, owner, event, workers, monkeypatch, point, status, has_chunks
):
    """P14：刪除不等待 worker，立即可重新匯出；worker 停止後繼續執行下一個 job。"""
    monkeypatch.setattr(jobs, "READ_BATCH_SIZE", 4)
    monkeypatch.setattr(jobs, "CHUNK_BYTES", 1000)
    await add_orders(sql, event, 10)
    job = await create_export(owner, event)
    with pause_at(point) as gate:
        running = asyncio.create_task(run_task(workers[0], TASK_NAME))
        await gate.reached()
        assert (await get_export(owner, job))["status"] == status
        assert (await sql.fetchval("SELECT count(*) FROM export_chunks") > 0) == has_chunks
        async with asyncio.timeout(5):
            await delete_export(owner, job)
            following = await create_export(owner, event)
        gate.release()
        await running
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0
    assert not list(jobs.WORK_DIRECTORY.glob("*"))
    await check_next_export(sql, owner, workers[0], following)


async def test_export_is_deleted_while_the_file_is_compressed(
    sql, owner, event, workers, monkeypatch
):
    """壓縮期間不使用資料庫，因此壓縮完成後才會停止，且不可寫入任何分段。"""
    await add_orders(sql, event, 10)
    job = await create_export(owner, event)
    loop = asyncio.get_running_loop()
    finishing, proceed = asyncio.Event(), threading.Event()
    finish = ReportWorkbook.finish

    def finish_later(*arguments, **options):
        if not finishing.is_set():
            loop.call_soon_threadsafe(finishing.set)
            proceed.wait(10)
        return finish(*arguments, **options)

    monkeypatch.setattr(ReportWorkbook, "finish", finish_later)
    running = asyncio.create_task(run_task(workers[0], TASK_NAME))
    async with asyncio.timeout(5):
        await finishing.wait()
        await delete_export(owner, job)
        following = await create_export(owner, event)
    proceed.set()
    assert await running
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0
    assert not list(jobs.WORK_DIRECTORY.glob("*"))
    await check_next_export(sql, owner, workers[0], following)


async def test_worker_stops_reading_after_the_export_is_deleted(
    sql, owner, event, workers, monkeypatch
):
    """最多再讀取一批，下一次更新進度時就停止，不會讀完所有訂單。"""
    monkeypatch.setattr(jobs, "READ_BATCH_SIZE", 2)
    await add_orders(sql, event, 10)
    job = await create_export(owner, event)
    read_orders = jobs._read_orders
    batches = 0

    async def count_batches(*arguments):
        nonlocal batches
        batches += 1
        return await read_orders(*arguments)

    monkeypatch.setattr(jobs, "_read_orders", count_batches)
    with pause_at(Checkpoint.EXPORT_BATCH_WRITTEN) as gate:
        running = asyncio.create_task(run_task(workers[0], TASK_NAME))
        await gate.reached()
        await delete_export(owner, job)
        gate.release()
        assert await running
    assert batches == 2


async def test_export_deleted_after_the_last_chunk_is_not_logged_as_finished(
    sql, owner, event, workers
):
    """所有分段都已寫入，只剩下 job 的結果。"""
    job = await create_export(owner, event)
    with pause_at(Checkpoint.EXPORT_CHUNK_COMMITTED) as gate:
        running = asyncio.create_task(run_task(workers[0], TASK_NAME))
        await gate.reached()
        await delete_export(owner, job)
        gate.release()
        assert await running
    await workers[0].logs.flush()
    logged = await sql.fetch("SELECT event FROM service_logs WHERE event LIKE 'export_%'")
    assert [row["event"] for row in logged if row["event"] != "export_created"] == [
        "export_started",
        "export_cancelled",
    ]


# 同時建立、刪除與多個 worker


async def test_simultaneous_requests_cannot_exceed_the_limit(api, sql, owner, event):
    """P13：不同活動與時區，因此不受唯一索引限制，只能依靠使用者的鎖。"""
    other_event = await create_published(api, owner)
    await warm_up(api)
    responses = await asyncio.gather(
        *(
            request_export(owner, target, timezone)
            for target in (event, other_event)
            for timezone in ("UTC", "GMT", "Asia/Tokyo", "Asia/Seoul")
        )
    )
    assert sorted(response.status_code for response in responses) == [202] * 3 + [429] * 5
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 3


async def test_simultaneous_deletions_succeed_once(api, sql, owner, event):
    job = await create_export(owner, event)
    await warm_up(api)
    responses = await asyncio.gather(*(request_deletion(owner, job) for _ in range(5)))
    assert sorted(response.status_code for response in responses) == [204] + [404] * 4
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 0


async def test_simultaneous_requests_create_one_job(api, sql, owner, event):
    await warm_up(api)
    responses = await asyncio.gather(*(request_export(owner, event) for _ in range(8)))
    assert sorted(response.status_code for response in responses) == [200] * 7 + [202]
    assert len({response.json()["id"] for response in responses}) == 1
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 1


async def test_job_is_executed_by_one_worker_at_a_time(sql, owner, event, workers):
    first, second = workers
    job = await create_export(owner, event)
    with pause_at(Checkpoint.EXPORT_RUN_LOCKED) as gate:
        running = asyncio.create_task(run_task(first, TASK_NAME))
        await gate.reached()
        async with asyncio.timeout(5):
            assert not await run_task(second, TASK_NAME)
        gate.release()
        assert await running
    assert await sql.fetchval("SELECT attempts FROM export_jobs") == 1
    await check_report(sql, owner, job)


async def test_job_finished_after_it_was_listed_is_not_repeated(sql, owner, event, workers):
    """列出之後、取得鎖之前已由其他 worker 完成。重做會刪除使用者正在下載的檔案。"""
    first, second = workers
    job = await create_export(owner, event)
    with pause_at(Checkpoint.EXPORT_RUN_LOCKED) as gate:
        late = asyncio.create_task(run_task(second, TASK_NAME))
        await gate.reached()
        # 由外部將 job 改為完成，等同在取得鎖之前就已完成
        await sql.execute("""
            UPDATE export_jobs SET status = 'succeeded', finished_at = now(), file_size = 1,
                                   expires_at = now() + interval '1 day'
        """)
        await sql.execute("INSERT INTO export_chunks VALUES ($1, 0, 'x')", job["id"])
        gate.release()
        assert not await late
    assert await sql.fetchval("SELECT attempts FROM export_jobs") == 0
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 1
    assert not await run_task(first, TASK_NAME)


async def test_worker_that_lost_its_lock_cannot_write(sql, owner, event, workers, monkeypatch):
    """鎖與寫入使用同一條連線：失去鎖的 worker 不會弄壞接手者的檔案。"""
    monkeypatch.setattr(jobs, "CHUNK_BYTES", 1000)
    first, second = workers
    await add_orders(sql, event, 100)
    job = await create_export(owner, event)
    with pause_at(Checkpoint.EXPORT_CHUNK_COMMITTED) as gate:
        running = asyncio.create_task(run_task(first, TASK_NAME))
        await gate.reached()
        await sql.execute("""
            SELECT pg_terminate_backend(pid) FROM pg_locks
            WHERE locktype = 'advisory' AND granted
              AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
        """)
        await wait_until_equal(lambda: held_locks(sql), 0)
        assert await run_task(second, TASK_NAME)
        gate.release()
        with pytest.raises(Exception):  # noqa: B017 - 依中斷的時間點，可能是不同的連線錯誤
            await running
    await check_report(sql, owner, job)


async def test_worker_that_lost_its_lock_keeps_the_files_of_the_other(
    sql, owner, event, workers, monkeypatch
):
    """產生檔案期間不使用資料庫，因此失去鎖的 worker 不會立即察覺。它結束時，接手者仍在執行。"""
    first, second = workers
    await add_orders(sql, event, 10)
    job = await create_export(owner, event)
    loop = asyncio.get_running_loop()
    finishing, proceed = asyncio.Event(), threading.Event()
    finish = ReportWorkbook.finish

    def finish_later(*arguments, **options):
        if not finishing.is_set():
            loop.call_soon_threadsafe(finishing.set)
            proceed.wait(10)
        return finish(*arguments, **options)

    monkeypatch.setattr(ReportWorkbook, "finish", finish_later)
    lost = asyncio.create_task(run_task(first, TASK_NAME))
    await finishing.wait()
    await sql.execute("""
        SELECT pg_terminate_backend(pid) FROM pg_locks
        WHERE locktype = 'advisory' AND granted
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
    """)
    await wait_until_equal(lambda: held_locks(sql), 0)
    with pause_at(Checkpoint.EXPORT_BATCH_WRITTEN) as gate:
        running = asyncio.create_task(run_task(second, TASK_NAME))
        await gate.reached()
        proceed.set()
        with pytest.raises(Exception):  # noqa: B017 - 檔案已被清除，或連線已中斷
            await lost
        gate.release()
        assert await running
    await check_report(sql, owner, job)
    assert not list(jobs.WORK_DIRECTORY.glob("*"))


async def test_two_workers_clean_up_simultaneously(sql, owner, event, workers):
    await create_export(owner, event)
    assert await run_task(workers[0], TASK_NAME)
    await sql.execute("UPDATE export_jobs SET expires_at = now() - interval '2 hours'")
    await asyncio.gather(*(run_task(worker, CLEANUP_TASK_NAME) for worker in workers))
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0


# 與匯入同時執行


@pytest.mark.parametrize("step", ["add_orders", "finish"])
async def test_import_finishes_while_a_file_is_generated(
    api, sql, owner, event, workers, monkeypatch, step
):
    """產生 Excel 占用 CPU，必須在 thread 內執行，否則同一個程序的匯入會停住。

    讓產生檔案的步驟停住，直到匯入完成才放行。在 event loop 內執行時，匯入永遠沒有機會完成。
    """
    await add_orders(sql, event, 10)
    job = await create_export(owner, event)
    importing = await create_import(owner, await create_draft(api, owner), csv_file(*seat_rows(10)))
    worker = workers[0]
    generating, imported = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    generate = getattr(ReportWorkbook, step)
    waited = []

    def wait_for_import(*arguments, **options):
        loop.call_soon_threadsafe(generating.set)
        waited.append(imported.wait(5))
        return generate(*arguments, **options)

    monkeypatch.setattr(ReportWorkbook, step, wait_for_import)
    exporting = asyncio.create_task(run_task(worker, TASK_NAME))
    await generating.wait()
    assert await run_task(worker, IMPORT_TASK_NAME)
    assert (await get_import(owner, importing))["status"] == "succeeded"
    imported.set()
    assert await exporting
    assert waited == [True]
    await check_report(sql, owner, job)


# 停止與被終止


async def test_stopping_the_worker_leaves_the_job_for_others(
    sql, owner, event, workers, monkeypatch
):
    """超過等待上限而中斷時，不可視為失敗，也不可留下暫存檔。"""
    monkeypatch.setattr("app.worker.runner.STOP_TIMEOUT_SECONDS", 0.1)
    first, second = workers
    await add_orders(sql, event, 10)
    job = await create_export(owner, event)
    stop = asyncio.Event()
    with pause_at(Checkpoint.EXPORT_BATCH_WRITTEN) as gate:
        running = asyncio.create_task(run_tasks(first, get_tasks("batch", first.settings), stop))
        await gate.reached()
        assert list(jobs.WORK_DIRECTORY.glob("*"))
        stop.set()
        async with asyncio.timeout(5):
            await running
    interrupted = await get_export(owner, job)
    assert (interrupted["status"], interrupted["failure_reason"]) == ("running", None)
    assert not list(jobs.WORK_DIRECTORY.glob("*"))
    await wait_until_equal(lambda: held_locks(sql), 0)
    assert await run_task(second, TASK_NAME)
    await check_report(sql, owner, job)


async def test_cancelling_waits_for_the_thread(workers):
    """thread 無法強制取消。先刪除它正在使用的檔案，之後的錯誤將無法判斷原因。"""
    finished = False

    def work() -> None:
        nonlocal finished
        time.sleep(0.2)
        finished = True

    running = asyncio.create_task(jobs._in_thread(work))
    await asyncio.sleep(0.05)
    running.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await running
    assert running.cancelled()
    assert finished


@pytest.mark.parametrize(
    ("point", "status", "processed", "has_chunks"),
    [
        (Checkpoint.EXPORT_RUN_LOCKED, "pending", 0, False),
        (Checkpoint.EXPORT_BATCH_WRITTEN, "running", jobs.READ_BATCH_SIZE, False),
        (Checkpoint.EXPORT_CHUNK_COMMITTED, "running", ORDER_COUNT, True),
        (Checkpoint.EXPORT_COMMITTED, "succeeded", ORDER_COUNT, True),
    ],
)
async def test_killed_worker_is_taken_over(
    sql, database_url, owner, event, point, status, processed, has_chunks
):
    """Q2.2：kill -9 之後由其他 worker 從頭執行，訂單不重複、不遺漏。"""
    await add_orders(sql, event, ORDER_COUNT)
    job = await create_export(owner, event)
    with worker_process("batch", database_url, CHECKPOINT_KILL_AT=point) as worker:
        assert worker.wait_for_exit() == KILLED
        assert "service_stopped" not in worker.output
    await wait_until_equal(lambda: held_locks(sql), 0)
    killed = await get_export(owner, job)
    assert (killed["status"], killed["processed_rows"]) == (status, processed)
    assert (await sql.fetchval("SELECT count(*) FROM export_chunks") > 0) == has_chunks
    if status == "running":
        # 前一次的分段若沒有清除，檔案會混合兩次的內容
        await sql.execute("INSERT INTO export_chunks VALUES ($1, 9999, 'leftover')", job["id"])

    async def current_status() -> str:
        return (await get_export(owner, job))["status"]

    with worker_process("batch", database_url, WORKER_POLL_INTERVAL_SECONDS="0.1"):
        await wait_until_equal(current_status, "succeeded")
        await wait_until_equal(lambda: held_locks(sql), 0)
    size = await sql.fetchval("SELECT sum(octet_length(data)) FROM export_chunks")
    assert size == await sql.fetchval("SELECT file_size FROM export_jobs")
    await check_report(sql, owner, job)
    assert not list(jobs.WORK_DIRECTORY.glob("*"))
