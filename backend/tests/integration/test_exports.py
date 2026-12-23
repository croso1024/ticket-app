"""報表的端點與執行結果（P1～P14）。"""

import json
from datetime import datetime, timedelta

import pytest

from app.modules.auth.roles import Role
from app.modules.auth.service import set_active, set_role
from app.modules.reports import jobs, service
from app.modules.reports.jobs import CLEANUP_TASK_NAME, MAX_ATTEMPTS, TASK_NAME
from tests.support.accounts import Account, log_in, sign_in
from tests.support.api import error_code
from tests.support.events import create_draft, create_published
from tests.support.exports import (
    add_orders,
    create_export,
    delete_export,
    download,
    export_report,
    exports_path,
    get_export,
    request_deletion,
    request_export,
    request_file,
)
from tests.support.orders import cancel_order, let_hold_expire, place_order, seat_ids
from tests.support.payments import FakePaymentGateway, pay, start_payment, use_gateway
from tests.support.worker import run_task, running_worker


@pytest.fixture
async def worker(database_url):
    async with running_worker(database_url) as runtime:
        yield runtime


@pytest.fixture
async def owner(api):
    return await sign_in(api)


@pytest.fixture
async def event(api, owner):
    return await create_published(api, owner, seats=20)


async def outcomes(account: Account, event, export_id: int) -> set[tuple[int, str | None]]:
    """查詢、下載與列表的結果。"""
    path = exports_path(event)
    responses = [
        await account.client.get(url)
        for url in (path, f"{path}/{export_id}", f"{path}/{export_id}/file")
    ]
    return {
        (response.status_code, error_code(response) if response.is_error else None)
        for response in responses
    }


async def change_role(api, account: Account, role: Role) -> Account:
    async with api.runtime.db.transaction() as connection:
        await set_role(connection, account.user.id, role)
    return Account(account.user, await log_in(api, account.user))


# 內容


async def test_job_returns_the_documented_content(api, sql, worker, owner, event):
    await place_order(owner, event)
    response = await request_export(owner, event)
    assert response.status_code == 202
    job = response.json()
    created_at = job.pop("created_at")
    assert datetime.fromisoformat(created_at).utcoffset() == timedelta(0)
    assert job == {
        "id": 1,
        "event_id": event["id"],
        "timezone": "Asia/Taipei",
        "status": "pending",
        "total_rows": None,
        "processed_rows": 0,
        "failure_reason": None,
        "started_at": None,
        "finished_at": None,
        "expires_at": None,
    }
    assert await run_task(worker, TASK_NAME)
    finished = await get_export(owner, job)
    assert (finished["status"], finished["total_rows"], finished["processed_rows"]) == (
        "succeeded", 1, 1,
    )  # fmt: skip
    finished_at = datetime.fromisoformat(finished["finished_at"])
    assert datetime.fromisoformat(finished["expires_at"]) - finished_at == timedelta(hours=24)
    # M13：背景工作沿用建立匯出的請求編號
    assert (
        await sql.fetchval("SELECT request_id FROM export_jobs")
        == (response.headers["X-Request-ID"])
    )
    assert not await run_task(worker, TASK_NAME)


async def test_file_response(worker, owner, event):
    job = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    response = await request_file(owner, job)
    assert response.headers["Content-Type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["Content-Disposition"] == (
        f'attachment; filename="event-{event["id"]}-report-{job["id"]}.xlsx"'
    )
    assert response.headers["Cache-Control"] == "no-store"
    assert int(response.headers["Content-Length"]) == len(response.content)


async def test_report_reflects_orders_made_through_the_api(api, sql, worker, owner, event):
    use_gateway(api, FakePaymentGateway())
    buyers = [await sign_in(api) for _ in range(6)]
    seats = await seat_ids(sql, event)
    paid = await place_order(buyers[0], event, seats=seats[:2])
    await pay(buyers[0], paid)
    refunded = await place_order(buyers[1], event, seats=seats[2:3])
    await pay(buyers[1], refunded)
    assert (await cancel_order(buyers[1], refunded)).status_code == 200
    pending = await place_order(buyers[2], event, seats=seats[3:4])
    processing = await place_order(buyers[3], event, seats=seats[4:5])
    await start_payment(buyers[3], processing)
    cancelled = await place_order(buyers[4], event, seats=seats[5:6])
    assert (await cancel_order(buyers[4], cancelled)).status_code == 200
    overdue = await place_order(buyers[5], event, seats=seats[6:7])
    await let_hold_expire(sql, overdue)

    # 其他活動的訂單不可出現
    other = await create_published(api, owner)
    await place_order(owner, other)

    report = await export_report(worker, owner, event)
    report.check_totals()
    assert {
        order_id: (order["訂單狀態"], order["最近一次付款"])
        for order_id, order in report.orders.items()
    } == {
        paid["id"]: ("已付款", "付款成功"),
        refunded["id"]: ("已取消", "退款中"),
        pending["id"]: ("等待付款", None),
        processing["id"]: ("付款處理中", "處理中"),
        cancelled["id"]: ("已取消", None),
        # B25：背景工作尚未處理時也顯示為逾時
        overdue["id"]: ("已逾時", None),
    }
    row = report.orders[paid["id"]]
    items = paid["items"]
    assert row["買家 Email"] == buyers[0].user.email
    assert row["座位"] == "、".join(
        f"{item['zone_code']} 區 {item['row_label']} 排 {item['seat_number']} 號" for item in items
    )
    assert (row["張數"], row["票價小計"], row["服務費"], row["總額"]) == (
        2, paid["subtotal"], paid["service_fee"], paid["total"],
    )  # fmt: skip
    assert report.summary["銷售總額"] == paid["total"]
    assert report.zones["A"] == {
        "區域": "A", "票價": 4800, "座位數": 20, "已售張數": 2, "票價小計": 9600,
    }  # fmt: skip
    assert report.zones["B"]["座位數"] == 0


async def test_requested_timezone_is_used(worker, owner, event):
    order = await place_order(owner, event)
    report = await export_report(worker, owner, event, "America/New_York")
    shown = report.orders[order["id"]]["建立時間（America/New_York）"]
    created_at = datetime.fromisoformat(order["created_at"])
    # 測試執行時可能是夏令或標準時間
    difference = created_at.replace(tzinfo=None, microsecond=0) - shown
    assert difference in (timedelta(hours=4), timedelta(hours=5))


async def test_all_batches_and_chunks_are_included(sql, worker, owner, event, monkeypatch):
    monkeypatch.setattr(jobs, "READ_BATCH_SIZE", 100)
    monkeypatch.setattr(jobs, "CHUNK_BYTES", 1000)
    await add_orders(sql, event, 300)
    report = await export_report(worker, owner, event)
    report.check_totals()
    expected = [row["id"] for row in await sql.fetch("SELECT id FROM orders ORDER BY id")]
    assert list(report.orders) == expected
    assert report.summary["已售張數"] == 200
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") > 5


async def test_draft_and_event_without_orders(api, worker, owner):
    report = await export_report(worker, owner, await create_draft(api, owner, seats=3))
    assert report.orders == {}
    assert (report.summary["銷售總額"], report.zones["A"]["座位數"]) == (0, 3)


# 建立


async def test_unfinished_job_is_reused(api, sql, worker, owner, event):
    """P6：只沿用自己、相同活動與時區、尚未完成的 job。"""
    first = await create_export(owner, event)
    again = await request_export(owner, event, "Asia/Taipei")
    assert (again.status_code, again.json()) == (200, first)
    await sql.execute("UPDATE export_jobs SET status = 'running'")
    assert (await request_export(owner, event)).json()["id"] == first["id"]
    await sql.execute("UPDATE export_jobs SET status = 'pending'")

    admin = await sign_in(api, Role.ADMIN)
    others = [
        await create_export(owner, event, "UTC"),
        await create_export(owner, await create_published(api, owner)),
        await create_export(admin, event),
    ]
    assert len({first["id"], *(job["id"] for job in others)}) == 4
    for _ in range(4):
        assert await run_task(worker, TASK_NAME)
    assert (await create_export(owner, event))["id"] not in {job["id"] for job in others}


# 數量上限


@pytest.mark.parametrize("role", Role)
async def test_unfinished_exports_are_limited_per_user(api, sql, owner, event, role):
    """P13：所有活動合計，且所有角色相同。已達上限時，重送既有的匯出仍為 200。"""
    account = owner if role is Role.USER else await sign_in(api, role)
    other_event = await create_published(api, owner)
    created = [
        await create_export(account, event, "UTC"),
        await create_export(account, event, "Asia/Tokyo"),
        await create_export(account, other_event, "UTC"),
    ]
    await sql.execute("UPDATE export_jobs SET status = 'running' WHERE id = $1", created[0]["id"])
    for target in (event, other_event):
        response = await request_export(account, target, "GMT")
        assert (response.status_code, error_code(response)) == (429, "too_many_exports")
        error = response.json()["error"]
        assert error["details"] == {"limit": 3}
        assert " 3 " in error["message"]
    for job in created:
        again = await request_export(account, {"id": job["event_id"]}, job["timezone"])
        assert (again.status_code, again.json()["id"]) == (200, job["id"])
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 3

    # 不影響其他人
    await create_export(await sign_in(api, Role.VIEWER), event, "GMT")


@pytest.mark.parametrize("ending", ["succeeded", "failed", "deleted"])
async def test_slot_is_released(sql, worker, owner, event, ending):
    first = await create_export(owner, event, "UTC")
    for timezone in ("Asia/Tokyo", "GMT"):
        await create_export(owner, event, timezone)
    assert (await request_export(owner, event)).status_code == 429
    match ending:
        case "succeeded":
            assert await run_task(worker, TASK_NAME)
            assert (await get_export(owner, first))["status"] == "succeeded"
        case "failed":
            await sql.execute(
                """
                UPDATE export_jobs SET status = 'failed', failure_reason = 'internal_error',
                                       finished_at = now()
                WHERE id = $1
                """,
                first["id"],
            )
        case "deleted":
            await delete_export(owner, first)
    await create_export(owner, event)
    # 只釋出一個名額
    assert (await request_export(owner, event, "Asia/Seoul")).status_code == 429


@pytest.mark.parametrize("timezone", ["", "Asia/Nowhere", "localtime", "../etc/passwd", 8, None])
async def test_invalid_timezone_is_rejected(sql, owner, event, timezone):
    response = await owner.client.post(exports_path(event), json={"timezone": timezone})
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    [field] = response.json()["error"]["details"]["fields"]
    assert field["field"] == "timezone"
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 0


async def test_undefined_field_is_rejected(owner, event):
    response = await owner.client.post(exports_path(event), json={"time_zone": "UTC"})
    assert (response.status_code, error_code(response)) == (422, "validation_failed")


async def test_jobs_are_listed_from_new_to_old(api, owner, event):
    created = [
        (await create_export(owner, event, name))["id"] for name in ("UTC", "Asia/Tokyo", "GMT")
    ]
    path = exports_path(event)
    first = (await owner.client.get(path, params={"limit": 2})).json()
    assert [job["id"] for job in first["items"]] == created[:0:-1]
    second = await owner.client.get(path, params={"limit": 2, "cursor": first["next_cursor"]})
    assert [job["id"] for job in second.json()["items"]] == created[:1]
    assert second.json()["next_cursor"] is None


# 權限


async def test_admin_and_viewer_can_export_published_events(api, worker, owner, event):
    """P1：Viewer 看到的報表與建立者完全相同，包含買家資料。"""
    await place_order(owner, event)
    expected = await export_report(worker, owner, event)
    for role in (Role.ADMIN, Role.VIEWER):
        report = await export_report(worker, await sign_in(api, role), event)
        assert report.sheets["訂單明細"] == expected.sheets["訂單明細"]


async def test_other_users_cannot_export(api, sql, owner, event):
    other = await sign_in(api)
    response = await request_export(other, event)
    assert (response.status_code, error_code(response)) == (403, "forbidden")
    job = await create_export(owner, event)
    assert await outcomes(other, event, job["id"]) == {(403, "forbidden")}

    draft = await create_draft(api, owner)
    for account in (other, await sign_in(api, Role.VIEWER)):
        response = await request_export(account, draft)
        assert (response.status_code, error_code(response)) == (404, "not_found")
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 1


async def test_jobs_are_visible_to_their_creator_and_admins(api, worker, owner, event):
    viewer = await sign_in(api, Role.VIEWER)
    job = await create_export(viewer, event)
    assert await run_task(worker, TASK_NAME)
    path = exports_path(event)
    for account in (owner, await sign_in(api, Role.VIEWER)):
        assert (await account.client.get(path)).json()["items"] == []
        for url in (f"{path}/{job['id']}", f"{path}/{job['id']}/file"):
            response = await account.client.get(url)
            assert (response.status_code, error_code(response)) == (404, "not_found")
    admin = await sign_in(api, Role.ADMIN)
    for account in (viewer, admin):
        assert await outcomes(account, event, job["id"]) == {(200, None)}
        assert len((await account.client.get(path)).json()["items"]) == 1


async def test_jobs_of_other_events_cannot_be_read_through_an_own_event(api, worker, owner, event):
    job = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    other = await create_published(api, owner)
    # 即使是同一人或 Admin，job 也必須屬於路徑中的活動
    for account in (owner, await sign_in(api, Role.ADMIN)):
        for url in (
            f"{exports_path(other)}/{job['id']}",
            f"{exports_path(other)}/{job['id']}/file",
        ):
            response = await account.client.get(url)
            assert (response.status_code, error_code(response)) == (404, "not_found")


async def test_permission_is_checked_again_after_the_role_changed(api, worker, owner, event):
    """匯出後失去報表權限，就不能再查詢與下載自己建立的 job。"""
    viewer = await sign_in(api, Role.VIEWER)
    job = await create_export(viewer, event)
    assert await run_task(worker, TASK_NAME)
    assert await outcomes(viewer, event, job["id"]) == {(200, None)}
    demoted = await change_role(api, viewer, Role.USER)
    assert await outcomes(demoted, event, job["id"]) == {(403, "forbidden")}

    # Admin 改為 User 後，只能看到自己活動的報表
    admin = await sign_in(api, Role.ADMIN)
    job = await create_export(admin, event)
    assert await run_task(worker, TASK_NAME)
    demoted = await change_role(api, admin, Role.USER)
    assert await outcomes(demoted, event, job["id"]) == {(403, "forbidden")}


async def test_draft_report_is_hidden_after_the_owner_became_a_viewer(api, worker, owner):
    draft = await create_draft(api, owner)
    job = await create_export(owner, draft)
    assert await run_task(worker, TASK_NAME)
    viewer = await change_role(api, owner, Role.VIEWER)
    assert await outcomes(viewer, draft, job["id"]) == {(404, "not_found")}


async def test_export_continues_after_the_creator_was_disabled(api, sql, worker, owner, event):
    """P9：與匯入相同（A5）。停用後無法登入，因此也無法下載。"""
    await create_export(owner, event)
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, owner.user.id, False)
    assert await run_task(worker, TASK_NAME)
    assert await sql.fetchval("SELECT status FROM export_jobs") == "succeeded"


# 刪除


@pytest.mark.parametrize("status", ["pending", "running", "succeeded", "failed"])
async def test_export_is_deleted(api, sql, worker, owner, event, status):
    """P14：任何狀態都可刪除，且只刪除指定的 job。"""
    kept = await create_export(owner, event, "UTC")
    assert await run_task(worker, TASK_NAME)
    job = await create_export(owner, event)
    if status == "succeeded":
        assert await run_task(worker, TASK_NAME)
    elif status == "running":
        await sql.execute("UPDATE export_jobs SET status = 'running' WHERE id = $1", job["id"])
        await sql.execute("INSERT INTO export_chunks VALUES ($1, 0, 'x')", job["id"])
    elif status == "failed":
        await sql.execute(
            """
            UPDATE export_jobs SET status = 'failed', failure_reason = 'internal_error',
                                   finished_at = now()
            WHERE id = $1
            """,
            job["id"],
        )
    assert (await get_export(owner, job))["status"] == status
    await delete_export(owner, job)

    path = f"{exports_path(event)}/{job['id']}"
    for response in (
        await owner.client.get(path),
        await owner.client.get(f"{path}/file"),
        # Nginx 可能重送
        await request_deletion(owner, job),
    ):
        assert (response.status_code, error_code(response)) == (404, "not_found")
    [listed] = (await owner.client.get(exports_path(event))).json()["items"]
    assert listed["id"] == kept["id"]
    assert [row["job_id"] for row in await sql.fetch("SELECT job_id FROM export_chunks")] == [
        kept["id"]
    ]
    await download(owner, kept)

    # 資料列已不存在，因此以日誌保留紀錄。沒有刪除時不記錄
    await api.runtime.logs.flush()
    [log] = await sql.fetch("SELECT payload FROM service_logs WHERE event = 'export_deleted'")
    assert json.loads(log["payload"]) == {"export_id": job["id"], "event_id": event["id"]}


async def test_only_the_creator_and_admins_can_delete(api, sql, owner, event):
    viewer = await sign_in(api, Role.VIEWER)
    admin = await sign_in(api, Role.ADMIN)
    for creator in (viewer, admin):
        job = await create_export(creator, event)
        # 活動的建立者與其他 Viewer 看不到別人的 job
        for account in (owner, await sign_in(api, Role.VIEWER)):
            response = await request_deletion(account, job)
            assert (response.status_code, error_code(response)) == (404, "not_found")
        response = await request_deletion(await sign_in(api), job)
        assert (response.status_code, error_code(response)) == (403, "forbidden")
        assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 1
        await delete_export(creator, job)
    for creator in (viewer, owner):
        await delete_export(admin, await create_export(creator, event))
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 0


async def test_jobs_of_other_events_cannot_be_deleted_through_an_own_event(api, owner, event):
    job = await create_export(owner, event)
    other = await create_published(api, owner)
    for account in (owner, await sign_in(api, Role.ADMIN)):
        response = await request_deletion(account, {**job, "event_id": other["id"]})
        assert (response.status_code, error_code(response)) == (404, "not_found")
    assert (await get_export(owner, job))["status"] == "pending"


async def test_deletion_permission_is_checked_again_after_the_role_changed(api, sql, owner, event):
    draft = await create_draft(api, owner)
    for creator, target, role, expected in (
        (await sign_in(api, Role.VIEWER), event, Role.USER, (403, "forbidden")),
        (await sign_in(api, Role.ADMIN), event, Role.USER, (403, "forbidden")),
        (owner, draft, Role.VIEWER, (404, "not_found")),
    ):
        job = await create_export(creator, target)
        changed = await change_role(api, creator, role)
        response = await request_deletion(changed, job)
        assert (response.status_code, error_code(response)) == expected
        assert await sql.fetchval("SELECT count(*) FROM export_jobs WHERE id = $1", job["id"]) == 1


# 尚未完成、失敗與過期


async def test_unfinished_and_failed_jobs_cannot_be_downloaded(sql, owner, event):
    job = await create_export(owner, event)
    for changes in (
        "status = 'pending'",
        "status = 'running'",
        "status = 'failed', failure_reason = 'internal_error', finished_at = now()",
    ):
        await sql.execute(f"UPDATE export_jobs SET {changes}")
        response = await request_file(owner, job)
        assert (response.status_code, error_code(response)) == (409, "job_not_ready")
        status = (await get_export(owner, job))["status"]
        assert response.json()["error"]["details"] == {"status": status}


async def test_job_that_never_finishes_is_abandoned(sql, worker, owner, event, monkeypatch):
    """P7：每次都中途結束的 job 不會被無限接手，之後可重新匯出。"""
    job = await create_export(owner, event)
    await sql.execute("UPDATE export_jobs SET status = 'running', attempts = $1", MAX_ATTEMPTS - 1)
    await sql.execute("ALTER TABLE export_chunks ADD CONSTRAINT broken CHECK (seq < 0)")
    try:
        with pytest.raises(Exception, match="broken"):
            await run_task(worker, TASK_NAME)
        assert (await get_export(owner, job))["status"] == "running"
        assert await run_task(worker, TASK_NAME)
    finally:
        await sql.execute("ALTER TABLE export_chunks DROP CONSTRAINT broken")
    abandoned = await get_export(owner, job)
    assert (abandoned["status"], abandoned["failure_reason"]) == ("failed", "internal_error")
    assert not list(jobs.WORK_DIRECTORY.glob("*"))
    assert (await create_export(owner, event))["id"] != job["id"]
    assert await run_task(worker, TASK_NAME)


async def expire(sql, age: str) -> None:
    await sql.execute(f"UPDATE export_jobs SET expires_at = now() - interval '{age}'")


async def test_expired_report_cannot_be_downloaded(sql, worker, owner, event):
    """P5：到期後立即拒絕。檔案多保留一小時，讓進行中的下載完成。"""
    job = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    await download(owner, job)
    await expire(sql, "1 second")
    for deleted_later in ("59 minutes", "61 minutes"):
        response = await request_file(owner, job)
        assert (response.status_code, error_code(response)) == (410, "export_expired")
        assert (await get_export(owner, job))["status"] == "succeeded"
        assert await sql.fetchval("SELECT count(*) FROM export_chunks") > 0
        await expire(sql, deleted_later)
        await run_task(worker, CLEANUP_TASK_NAME)
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0
    response = await request_file(owner, job)
    assert (response.status_code, error_code(response)) == (410, "export_expired")
    assert (await get_export(owner, job))["status"] == "succeeded"


async def test_cleanup_keeps_reports_that_have_not_expired(sql, worker, owner, event):
    expired = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    await expire(sql, "2 hours")
    kept = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    await run_task(worker, CLEANUP_TASK_NAME)
    assert not await run_task(worker, CLEANUP_TASK_NAME)
    assert (await request_file(owner, expired)).status_code == 410
    await download(owner, kept)


async def test_download_is_interrupted_when_the_content_disappears(
    api, sql, worker, owner, event, monkeypatch
):
    """不可回傳不完整的檔案卻看似成功。"""
    monkeypatch.setattr(jobs, "CHUNK_BYTES", 1000)
    job = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    await sql.execute("DELETE FROM export_chunks WHERE seq = 1")
    with pytest.raises(Exception, match="缺少第 1 段"):
        await request_file(owner, job)
    assert await logged_error_type(api, sql) == "ExportFileMissingError"


async def logged_error_type(api, sql) -> str:
    await api.runtime.logs.flush()
    payload = await sql.fetchval(
        "SELECT payload FROM service_logs WHERE event = 'unhandled_exception'"
    )
    return json.loads(payload)["error_type"]


async def test_download_is_interrupted_when_the_export_is_deleted(
    api, sql, worker, owner, event, monkeypatch
):
    """P14：同樣中斷連線，但日誌可與檔案損壞區分。"""
    monkeypatch.setattr(jobs, "CHUNK_BYTES", 1000)
    job = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    read_chunks = service._read_chunks

    async def delete_after_the_first_chunk(*arguments):
        chunks = read_chunks(*arguments)
        yield await anext(chunks)
        await delete_export(owner, job)
        async for chunk in chunks:
            yield chunk

    monkeypatch.setattr(service, "_read_chunks", delete_after_the_first_chunk)
    with pytest.raises(Exception, match="在下載途中被刪除"):
        await request_file(owner, job)
    assert await logged_error_type(api, sql) == "ExportDeletedError"


async def test_export_deleted_before_the_download_starts_is_not_reported_as_expired(
    worker, owner, event, monkeypatch
):
    job = await create_export(owner, event)
    assert await run_task(worker, TASK_NAME)
    load_job = service._load_job

    async def delete_after_loading(*arguments):
        loaded = await load_job(*arguments)
        await delete_export(owner, job)
        return loaded

    monkeypatch.setattr(service, "_load_job", delete_after_loading)
    response = await request_file(owner, job)
    assert (response.status_code, error_code(response)) == (404, "not_found")


async def test_exports_are_deleted_with_the_event(api, sql, worker, owner):
    draft = await create_draft(api, owner)
    await create_export(owner, draft)
    assert await run_task(worker, TASK_NAME)
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") > 0
    assert (await owner.client.delete(f"/events/{draft['id']}")).status_code == 204
    assert await sql.fetchval("SELECT count(*) FROM export_jobs") == 0
    assert await sql.fetchval("SELECT count(*) FROM export_chunks") == 0
