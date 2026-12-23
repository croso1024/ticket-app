"""匯入在同時操作、多個 worker 與程序被終止時的行為。"""

import asyncio
import threading
import time
from collections import Counter

import asyncpg
import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.seat_import import jobs
from app.modules.seat_import.jobs import TASK_NAME
from app.worker.runner import run_tasks
from app.worker.tasks import get_tasks
from tests.support.accounts import sign_in
from tests.support.api import error_code, warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_draft
from tests.support.imports import (
    create_import,
    csv_file,
    get_import,
    import_file,
    request_import,
    seat_rows,
)
from tests.support.processes import KILLED, worker_process
from tests.support.waiting import wait_until_equal
from tests.support.worker import run_task, running_worker

VALID = csv_file("A,R1,1", "A,R1,2")
# 分成多批寫入
LARGE_COUNT = 25_000
LARGE = csv_file(*seat_rows(LARGE_COUNT))


@pytest.fixture
async def owner(api):
    return await sign_in(api)


@pytest.fixture
async def draft(api, owner):
    return await create_draft(api, owner)


@pytest.fixture
async def workers(database_url):
    async with (
        running_worker(database_url) as first,
        running_worker(database_url) as second,
    ):
        yield first, second


async def publish(owner, draft):
    return await owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})


async def seat_count(sql: asyncpg.Connection) -> int:
    return await sql.fetchval("SELECT count(*) FROM seats")


async def held_locks(sql: asyncpg.Connection) -> int:
    return await sql.fetchval("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'advisory' AND granted
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
    """)


# 同時上傳


async def test_same_file_uploaded_simultaneously_creates_one_job(api, sql, owner, draft):
    await warm_up(api)
    responses = await asyncio.gather(*(request_import(owner, draft, VALID) for _ in range(8)))
    assert Counter(response.status_code for response in responses) == {202: 1, 200: 7}
    assert len({response.json()["id"] for response in responses}) == 1
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 1


async def test_different_files_uploaded_simultaneously_only_one_is_accepted(api, sql, owner, draft):
    """I6：其餘得到 import_in_progress，而不是由資料庫的限制造成的系統錯誤。"""
    await warm_up(api)
    files = [csv_file(f"A,R1,{number}") for number in range(1, 9)]
    responses = await asyncio.gather(*(request_import(owner, draft, file) for file in files))
    outcomes = Counter(
        (response.status_code, error_code(response) if response.is_error else None)
        for response in responses
    )
    assert outcomes == {(202, None): 1, (409, "import_in_progress"): 7}
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 1


async def test_second_upload_waits_for_the_first(sql, owner, draft):
    """固定先後順序：第一個請求尚未建立 job 時，第二個必須等待，不可先行判斷。"""
    with pause_at(Checkpoint.IMPORT_CREATE_LOCKED) as gate:
        first = asyncio.create_task(request_import(owner, draft, VALID))
        await gate.reached()
        second = asyncio.create_task(request_import(owner, draft, VALID))
        await wait_until_blocked(sql)
        gate.release()
        responses = await asyncio.gather(first, second)
    assert [response.status_code for response in responses] == [202, 200]
    assert responses[0].json()["id"] == responses[1].json()["id"]


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ("content_hash = sha256('x'), status = 'pending'", "import_jobs_active_key"),
        (
            "status = 'failed', failure_reason = 'invalid_file', finished_at = now()",
            "import_jobs_content_key",
        ),
    ],
)
async def test_database_rejects_duplicate_jobs(sql, owner, draft, changes, constraint):
    """第二層保護：即使應用程式沒有鎖定活動，資料庫也不接受。"""
    await create_import(owner, draft, VALID)
    with pytest.raises(asyncpg.UniqueViolationError) as raised:
        async with sql.transaction():
            await sql.execute("CREATE TEMP TABLE copied ON COMMIT DROP AS TABLE import_jobs")
            await sql.execute(f"UPDATE copied SET {changes}")
            await sql.execute("""
                INSERT INTO import_jobs (event_id, file_name, file_format, content_hash, mode,
                                         status, failure_reason, request_id, finished_at)
                SELECT event_id, file_name, file_format, content_hash, mode,
                       status, failure_reason, request_id, finished_at
                FROM copied
            """)
    assert raised.value.constraint_name == constraint


# 匯入與發布


async def test_publishing_while_a_file_is_being_accepted(sql, owner, draft, workers):
    """上傳已鎖定活動、尚未建立 job 時，發布必須等待，之後得知有進行中的匯入。"""
    await import_file(workers[0], owner, draft, VALID)
    with pause_at(Checkpoint.IMPORT_CREATE_LOCKED) as gate:
        uploading = asyncio.create_task(request_import(owner, draft, csv_file("A,R2,1")))
        await gate.reached()
        publishing = asyncio.create_task(publish(owner, draft))
        await wait_until_blocked(sql)
        gate.release()
        assert (await uploading).status_code == 202
    response = await publishing
    assert (response.status_code, error_code(response)) == (409, "import_in_progress")


async def test_uploading_while_the_event_is_being_published(sql, owner, draft, workers):
    await import_file(workers[0], owner, draft, VALID)
    with pause_at(Checkpoint.EVENT_PUBLISH_LOCKED) as gate:
        publishing = asyncio.create_task(publish(owner, draft))
        await gate.reached()
        uploading = asyncio.create_task(request_import(owner, draft, csv_file("A,R2,1")))
        await wait_until_blocked(sql)
        gate.release()
        assert (await publishing).status_code == 200
    response = await uploading
    assert (response.status_code, error_code(response)) == (409, "event_already_published")
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 1


async def test_publishing_before_and_during_writing(sql, owner, draft, workers):
    """I1：已領取時拒絕發布。寫入途中則等待，發布後的座位必須完整，不可只有一部分。"""
    job = await create_import(owner, draft, LARGE)
    with pause_at(Checkpoint.IMPORT_RUN_LOCKED) as claimed:
        running = asyncio.create_task(run_task(workers[0], TASK_NAME))
        await claimed.reached()
        response = await publish(owner, draft)
        assert (response.status_code, error_code(response)) == (409, "import_in_progress")
        with pause_at(Checkpoint.IMPORT_BATCH_WRITTEN) as writing:
            claimed.release()
            await writing.reached()
            publishing = asyncio.create_task(publish(owner, draft))
            await wait_until_blocked(sql)
            assert await seat_count(sql) == 0
            writing.release()
            assert await running
    assert (await publishing).status_code == 200
    assert await seat_count(sql) == LARGE_COUNT
    assert (await get_import(owner, job))["status"] == "succeeded"


async def test_progress_is_visible_before_the_seats_are_committed(
    sql, owner, draft, workers, monkeypatch
):
    """每次更新後都由另一條連線讀取，確認外界立即看得到。"""
    job = await create_import(owner, draft, LARGE)
    seen = []
    update, parse = jobs._update_progress, jobs.parse_file

    async def observed_update(*arguments):
        await update(*arguments)
        current = await get_import(owner, job)
        assert (current["status"], await seat_count(sql)) == ("running", 0)
        seen.append((current["phase"], current["processed_rows"], current["total_rows"]))

    def slow_parse(content, file_format, zones, progress):
        progress.processed_rows = 1234
        time.sleep(0.3)
        return parse(content, file_format, zones, progress)

    monkeypatch.setattr(jobs, "PROGRESS_INTERVAL_SECONDS", 0.1)
    monkeypatch.setattr(jobs, "_update_progress", observed_update)
    monkeypatch.setattr(jobs, "parse_file", slow_parse)
    assert await run_task(workers[0], TASK_NAME)
    assert seen[0] == ("validating", 1234, None)
    assert [item for item in seen if item[0] == "writing"] == [
        ("writing", processed, LARGE_COUNT) for processed in (0, 10_000, 20_000, 25_000)
    ]
    finished = await get_import(owner, job)
    assert (finished["phase"], finished["processed_rows"]) == (None, LARGE_COUNT)


async def test_late_progress_does_not_change_a_finished_job(owner, draft, workers):
    """失去鎖的 worker 可能在其他 worker 完成後才更新進度。"""
    first, second = workers
    finished = await import_file(first, owner, draft, VALID)
    await jobs._update_progress(second.db, finished["id"], "writing", 1, 9)
    assert await get_import(owner, finished) == finished


# 多個 worker


async def test_job_is_executed_by_one_worker_at_a_time(sql, owner, draft, workers):
    """已有 worker 執行時，另一個不等待也不執行。"""
    first, second = workers
    job = await create_import(owner, draft, VALID)
    with pause_at(Checkpoint.IMPORT_RUN_LOCKED) as gate:
        running = asyncio.create_task(run_task(first, TASK_NAME))
        await gate.reached()
        async with asyncio.timeout(5):
            assert not await run_task(second, TASK_NAME)
        gate.release()
        assert await running
    assert await sql.fetchval("SELECT attempts FROM import_jobs") == 1
    assert (await get_import(owner, job))["imported_count"] == 2


async def test_job_finished_after_it_was_listed_is_not_repeated(
    sql, owner, draft, workers, monkeypatch
):
    """列出之後、取得鎖之前已由其他 worker 完成。沒有重新確認時，會得到全部重複的錯誤結果。"""
    first, second = workers
    job = await create_import(owner, draft, VALID)
    listed, proceed = asyncio.Event(), asyncio.Event()
    session_lock = second.db.session_lock

    def lock_later(name):
        class Delayed:
            async def __aenter__(self):
                listed.set()
                await proceed.wait()
                self.lock = session_lock(name)
                return await self.lock.__aenter__()

            async def __aexit__(self, *error):
                return await self.lock.__aexit__(*error)

        return Delayed()

    monkeypatch.setattr(second.db, "session_lock", lock_later)
    late = asyncio.create_task(run_task(second, TASK_NAME))
    await listed.wait()
    assert await run_task(first, TASK_NAME)
    finished = await get_import(owner, job)
    proceed.set()
    assert not await late
    assert await get_import(owner, job) == finished
    assert (finished["status"], finished["error_count"]) == ("succeeded", 0)
    assert await sql.fetchval("SELECT attempts FROM import_jobs") == 1


async def test_running_job_does_not_block_other_events(api, owner, draft, workers):
    first, second = workers
    blocked = await create_import(owner, draft, VALID)
    other = await create_import(owner, await create_draft(api, owner), VALID)
    with pause_at(Checkpoint.IMPORT_RUN_LOCKED) as gate:
        running = asyncio.create_task(run_task(first, TASK_NAME))
        await gate.reached()
        assert await run_task(second, TASK_NAME)
        assert (await get_import(owner, other))["status"] == "succeeded"
        assert (await get_import(owner, blocked))["status"] == "pending"
        gate.release()
        await running


async def test_lock_is_released_after_every_job(api, sql, owner, draft, workers):
    """歸還連線池不會釋放鎖。留下的鎖會讓之後失敗的 job 無法被接手。"""
    await import_file(workers[0], owner, draft, VALID)
    await wait_until_equal(lambda: held_locks(sql), 0)
    other = await create_draft(api, owner)
    await create_import(owner, other, csv_file("A,R3,1"))
    await sql.execute("ALTER TABLE seats ADD CONSTRAINT broken CHECK (row_label <> 'R3')")
    try:
        with pytest.raises(Exception, match="broken"):
            await run_task(workers[0], TASK_NAME)
    finally:
        await sql.execute("ALTER TABLE seats DROP CONSTRAINT broken")
    await wait_until_equal(lambda: held_locks(sql), 0)
    assert await run_task(workers[1], TASK_NAME)
    assert await seat_count(sql) == 3


async def test_losing_the_connection_also_loses_the_seats(sql, owner, draft, workers):
    """鎖與寫入使用同一條連線：失去鎖的 worker 不可能再提交，另一個可安全接手。"""
    first, second = workers
    job = await create_import(owner, draft, LARGE)
    with pause_at(Checkpoint.IMPORT_BATCH_WRITTEN) as gate:
        running = asyncio.create_task(run_task(first, TASK_NAME))
        await gate.reached()
        terminated = await sql.fetchval("""
            SELECT count(pg_terminate_backend(pid)) FROM pg_locks
            WHERE locktype = 'advisory' AND granted
              AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
        """)
        assert terminated == 1
        await wait_until_equal(lambda: held_locks(sql), 0)
        # 第一個 worker 的 transaction 若仍存在，這裡會一直等待活動的鎖
        async with asyncio.timeout(10):
            assert await run_task(second, TASK_NAME)
        gate.release()
        with pytest.raises(Exception):  # noqa: B017 - 依中斷的時間點，可能是不同的連線錯誤
            await running
    assert await seat_count(sql) == LARGE_COUNT
    finished = await get_import(owner, job)
    assert (finished["status"], finished["imported_count"]) == ("succeeded", LARGE_COUNT)


# 停止與被終止


async def test_stopping_the_worker_leaves_the_job_for_others(
    sql, owner, draft, workers, monkeypatch
):
    """超過等待上限而中斷時，不可視為失敗。"""
    monkeypatch.setattr("app.worker.runner.STOP_TIMEOUT_SECONDS", 0.1)
    first, second = workers
    job = await create_import(owner, draft, LARGE)
    stop = asyncio.Event()
    with pause_at(Checkpoint.IMPORT_BATCH_WRITTEN) as gate:
        running = asyncio.create_task(run_tasks(first, get_tasks("batch", first.settings), stop))
        await gate.reached()
        stop.set()
        async with asyncio.timeout(5):
            await running
    interrupted = await get_import(owner, job)
    assert (interrupted["status"], interrupted["failure_reason"]) == ("running", None)
    assert await seat_count(sql) == 0
    await wait_until_equal(lambda: held_locks(sql), 0)
    assert await run_task(second, TASK_NAME)
    assert await seat_count(sql) == LARGE_COUNT


async def test_parsing_stops_with_the_worker(owner, draft, workers, monkeypatch):
    """thread 無法強制取消，因此必須得知應該停止，否則程序會一直等到解析結束。"""
    first, _ = workers
    await create_import(owner, draft, VALID)
    seen = {}
    finished = threading.Event()
    loop = asyncio.get_running_loop()
    parsing = asyncio.Event()

    def slow_parse(content, file_format, zones, progress):
        loop.call_soon_threadsafe(parsing.set)
        deadline = time.monotonic() + 5
        while not progress.should_stop and time.monotonic() < deadline:
            time.sleep(0.01)
        seen["stopped"] = progress.should_stop
        finished.set()
        raise jobs.InvalidFileError("stopped")

    monkeypatch.setattr(jobs, "parse_file", slow_parse)
    running = asyncio.create_task(run_task(first, TASK_NAME))
    async with asyncio.timeout(10):
        await parsing.wait()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert await asyncio.to_thread(finished.wait, 10)
    assert seen["stopped"]


@pytest.mark.parametrize(
    ("point", "status", "committed"),
    [
        (Checkpoint.IMPORT_RUN_LOCKED, "pending", 0),
        (Checkpoint.IMPORT_BATCH_WRITTEN, "running", 0),
        (Checkpoint.IMPORT_COMMITTED, "succeeded", LARGE_COUNT),
    ],
)
async def test_killed_worker_is_taken_over(
    sql, database_url, owner, draft, point, status, committed
):
    """Q2.2：kill -9 之後由其他 worker 接手，座位不重複、不遺漏。"""
    job = await create_import(owner, draft, LARGE, mode="skip_invalid")
    with worker_process("batch", database_url, CHECKPOINT_KILL_AT=point) as worker:
        assert worker.wait_for_exit() == KILLED
        assert "service_stopped" not in worker.output
        # 連線中斷後，資料庫才會撤銷 transaction 並放開鎖
        await wait_until_equal(lambda: held_locks(sql), 0)
        assert await seat_count(sql) == committed
        assert (await get_import(owner, job))["status"] == status

    async def current_status() -> str:
        return (await get_import(owner, job))["status"]

    with worker_process("batch", database_url, WORKER_POLL_INTERVAL_SECONDS="0.1"):
        await wait_until_equal(current_status, "succeeded")
    finished = await get_import(owner, job)
    assert (finished["imported_count"], finished["error_count"]) == (LARGE_COUNT, 0)
    distinct = await sql.fetchval(
        "SELECT count(DISTINCT (zone_id, row_label, seat_number)) FROM seats"
    )
    assert (await seat_count(sql), distinct) == (LARGE_COUNT, LARGE_COUNT)
    assert await sql.fetchval("SELECT count(*) FROM import_chunks") == 0


async def test_another_running_worker_takes_over(sql, database_url, owner, draft):
    """兩個 worker 都已在執行：第一個被終止後，不需重新啟動任何程序。"""

    async def wait_until_ready(process) -> None:
        while "worker_ready" not in process.output:
            assert process.process.poll() is None, process.output
            await asyncio.sleep(0.02)

    with worker_process(
        "batch",
        database_url,
        CHECKPOINT_KILL_AT=Checkpoint.IMPORT_BATCH_WRITTEN,
        WORKER_POLL_INTERVAL_SECONDS="0.05",
    ) as killed:
        await wait_until_ready(killed)
        # 後啟動且輪詢間隔較長，因此一定由上方的 worker 先領取
        with worker_process("batch", database_url, WORKER_POLL_INTERVAL_SECONDS="3") as other:
            await wait_until_ready(other)
            # 第一次輪詢在啟動後立即執行，等它結束後才建立 job
            await asyncio.sleep(0.3)
            job = await create_import(owner, draft, LARGE)
            assert killed.wait_for_exit() == KILLED

            async def status() -> str:
                return (await get_import(owner, job))["status"]

            await wait_until_equal(status, "succeeded")
            assert other.process.poll() is None
    assert await seat_count(sql) == LARGE_COUNT
    assert await sql.fetchval("SELECT attempts FROM import_jobs") == 2
