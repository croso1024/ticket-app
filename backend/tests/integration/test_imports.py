"""座位匯入的端點與執行結果（I1、I3～I15）。"""

import asyncio
import contextlib
import csv
import gc
import io
import json
import weakref

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.auth.roles import Role
from app.modules.auth.service import set_active, set_role
from app.modules.seat_import import jobs, service, uploads
from app.modules.seat_import.jobs import MAX_ATTEMPTS, TASK_NAME
from app.modules.seat_import.parser import InvalidFileError
from app.modules.seat_import.uploads import MAX_BODY_BYTES, MAX_FILE_BYTES
from tests.support.accounts import log_in, sign_in
from tests.support.api import error_code
from tests.support.events import create_draft, create_published
from tests.support.imports import (
    HEADER,
    create_import,
    csv_file,
    get_import,
    import_file,
    json_file,
    request_import,
    seat_rows,
)
from tests.support.worker import run_task, running_worker

VALID = csv_file("A,R1,1", "A,R1,2", "B,R1,1")
# 第 3 列的區域不存在，第 4 與第 5 列互相重複
WITH_ERRORS = csv_file("A,R1,1", "Z,R1,1", "A,R1,2", "A,R1,2", "B,R1,1")


@pytest.fixture
async def worker(database_url):
    async with running_worker(database_url) as runtime:
        yield runtime


@pytest.fixture
async def owner(api):
    return await sign_in(api)


@pytest.fixture
async def draft(api, owner):
    return await create_draft(api, owner)


async def seats(sql) -> list[tuple[str, str, int]]:
    rows = await sql.fetch("""
        SELECT zone_code, row_label, seat_number
        FROM seats JOIN event_zones ON event_zones.id = zone_id
        ORDER BY zone_code, row_label, seat_number
    """)
    return [tuple(row) for row in rows]


# 建立與執行


async def test_import_returns_the_documented_content(api, sql, worker, owner, draft):
    response = await request_import(owner, draft, VALID, name="C:\\場館\\座位.CSV")
    assert response.status_code == 202
    job = response.json()
    created_at = job.pop("created_at")
    assert created_at.endswith("Z")
    assert job == {
        "id": job["id"],
        "event_id": draft["id"],
        "file_name": "座位.CSV",
        "mode": "all_or_nothing",
        "status": "pending",
        "phase": None,
        "total_rows": None,
        "processed_rows": 0,
        "imported_count": 0,
        "error_count": 0,
        "errors": [],
        "failure_reason": None,
        "started_at": None,
        "finished_at": None,
    }
    assert await run_task(worker, TASK_NAME)
    finished = await get_import(owner, job)
    assert created_at <= finished.pop("started_at") <= finished.pop("finished_at")
    assert finished == {
        **{key: value for key, value in job.items() if not key.endswith("_at")},
        "created_at": created_at,
        "status": "succeeded",
        "total_rows": 3,
        "processed_rows": 3,
        "imported_count": 3,
    }
    assert await seats(sql) == [("A", "R1", 1), ("A", "R1", 2), ("B", "R1", 1)]
    # 沒有其他工作，也不保留檔案內容
    assert not await run_task(worker, TASK_NAME)
    assert await sql.fetchval("SELECT count(*) FROM import_chunks") == 0


async def test_imported_seats_can_be_published(api, worker, owner, draft):
    await import_file(worker, owner, draft, json_file(("A", "R1", 1)), name="seats.json")
    response = await owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
    assert response.status_code == 200


async def test_all_or_nothing_writes_nothing_when_any_row_is_invalid(sql, worker, owner, draft):
    job = await import_file(worker, owner, draft, WITH_ERRORS)
    assert (job["status"], job["failure_reason"]) == ("failed", "invalid_rows")
    assert (job["total_rows"], job["processed_rows"]) == (5, 5)
    assert (job["imported_count"], job["error_count"]) == (0, 3)
    assert job["errors"] == [
        {"row": 3, "reason": "unknown_zone", "message": "區域 Z 不屬於此活動"},
        {"row": 4, "reason": "duplicate_in_file", "message": "座位與第 5 列重複"},
        {"row": 5, "reason": "duplicate_in_file", "message": "座位與第 4 列重複"},
    ]
    assert await seats(sql) == []


async def test_skip_invalid_writes_the_valid_rows(sql, worker, owner, draft):
    job = await import_file(worker, owner, draft, WITH_ERRORS, mode="skip_invalid")
    assert (job["status"], job["failure_reason"]) == ("succeeded", None)
    assert (job["imported_count"], job["error_count"]) == (2, 3)
    assert await seats(sql) == [("A", "R1", 1), ("B", "R1", 1)]


async def test_existing_seats_are_errors(api, sql, worker, owner, draft):
    await import_file(worker, owner, draft, VALID)
    # 其他活動有相同位置的座位不算重複
    other = await create_draft(api, owner)
    assert (await import_file(worker, owner, other, VALID))["status"] == "succeeded"

    content = csv_file("A,R1,9", "A,R1,2", "Z,R1,1")
    job = await import_file(worker, owner, draft, content, mode="skip_invalid")
    assert (job["status"], job["imported_count"]) == ("succeeded", 1)
    assert job["errors"] == [
        {"row": 3, "reason": "existing_seat", "message": "座位已存在"},
        {"row": 4, "reason": "unknown_zone", "message": "區域 Z 不屬於此活動"},
    ]
    assert await sql.fetchval("SELECT count(*) FROM seats") == 7


async def test_skip_invalid_succeeds_even_without_valid_rows(worker, owner, draft):
    job = await import_file(worker, owner, draft, csv_file("Z,R1,1"), mode="skip_invalid")
    assert (job["status"], job["imported_count"], job["error_count"]) == ("succeeded", 0, 1)


@pytest.mark.parametrize("mode", ["all_or_nothing", "skip_invalid"])
@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "invalid_file"),
        (b"not a csv", "invalid_file"),
        (csv_file(*seat_rows(100_001)), "too_many_rows"),
    ],
    ids=["empty", "unreadable", "too-many-rows"],
)
async def test_unusable_files_fail_in_both_modes(sql, worker, owner, draft, content, reason, mode):
    """I13：檔案無法解析或列數過多時，不寫入任何座位。"""
    job = await import_file(worker, owner, draft, content, mode=mode)
    assert (job["status"], job["failure_reason"]) == ("failed", reason)
    assert (job["total_rows"], job["error_count"], job["imported_count"]) == (None, 0, 0)
    assert await seats(sql) == []


async def test_logs_use_the_request_id_of_the_upload(sql, worker, owner, draft):
    """M13：背景工作沿用建立 job 的請求編號。"""
    response = await owner.client.post(
        f"/events/{draft['id']}/imports",
        files={"file": ("seats.csv", VALID)},
        headers={"X-Request-ID": "req-import"},
    )
    assert response.status_code == 202
    await run_task(worker, TASK_NAME)
    await worker.logs.flush()
    rows = await sql.fetch(
        "SELECT event, request_id FROM service_logs WHERE service = 'worker' AND event ~ '^import'"
    )
    assert {tuple(row) for row in rows} == {
        ("import_started", "req-import"),
        ("import_finished", "req-import"),
    }


async def test_deactivated_owner_does_not_stop_the_import(api, sql, worker, owner, draft):
    """A5：權限只在建立 job 時檢查。"""
    await create_import(owner, draft, VALID)
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, owner.user.id, False)
    assert await run_task(worker, TASK_NAME)
    assert await sql.fetchval("SELECT status FROM import_jobs") == "succeeded"
    assert len(await seats(sql)) == 3


# 重複上傳


async def test_same_file_and_mode_returns_the_existing_job(sql, worker, owner, draft):
    """I4、I7：執行中與結束後都回傳既有的 job，失敗時也是。"""
    first = await create_import(owner, draft, WITH_ERRORS)
    pending = await request_import(owner, draft, WITH_ERRORS, name="renamed.csv")
    assert (pending.status_code, pending.json()) == (200, first)
    await run_task(worker, TASK_NAME)
    failed = await request_import(owner, draft, WITH_ERRORS)
    assert (failed.status_code, failed.json()["id"]) == (200, first["id"])
    assert (failed.json()["status"], len(failed.json()["errors"])) == ("failed", 3)
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 1


async def test_other_mode_is_allowed_only_when_nothing_was_imported(worker, owner, draft):
    """I3。"""
    first = await create_import(owner, draft, WITH_ERRORS)
    running = await request_import(owner, draft, WITH_ERRORS, mode="skip_invalid")
    assert (running.status_code, running.json()["id"]) == (200, first["id"])
    assert running.json()["mode"] == "all_or_nothing"
    await run_task(worker, TASK_NAME)

    second = await import_file(worker, owner, draft, WITH_ERRORS, mode="skip_invalid")
    assert second["imported_count"] == 2
    # 回傳相同模式的 job，而不是最新的
    again = await request_import(owner, draft, WITH_ERRORS)
    assert (again.status_code, again.json()["id"]) == (200, first["id"])


async def test_other_mode_returns_the_job_that_imported_seats(worker, owner, draft):
    first = await import_file(worker, owner, draft, VALID)
    again = await request_import(owner, draft, VALID, mode="skip_invalid")
    assert (again.status_code, again.json()["id"]) == (200, first["id"])


async def test_file_saved_with_the_wrong_extension_can_be_uploaded_again(worker, owner, draft):
    """I16：格式不同時不算重複，否則改正副檔名後只會得到先前的失敗結果。"""
    wrong = await import_file(worker, owner, draft, VALID, name="seats.json")
    assert wrong["failure_reason"] == "invalid_file"
    assert (await import_file(worker, owner, draft, VALID))["status"] == "succeeded"


async def test_same_file_for_another_event_is_a_new_job(api, worker, owner, draft):
    await import_file(worker, owner, draft, VALID)
    await create_import(owner, await create_draft(api, owner), VALID)


async def test_only_one_import_at_a_time(owner, draft, api):
    """I6。其他活動不受影響。"""
    job = await create_import(owner, draft, VALID)
    response = await request_import(owner, draft, WITH_ERRORS)
    assert (response.status_code, error_code(response)) == (409, "import_in_progress")
    assert response.json()["error"]["details"] == {"import_id": job["id"]}
    await create_import(owner, await create_draft(api, owner), WITH_ERRORS)


async def test_published_event_rejects_new_files(worker, owner, draft):
    first = await import_file(worker, owner, draft, VALID)
    published = await owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
    assert published.status_code == 200
    # 重送相同的檔案仍得到既有的 job
    again = await request_import(owner, draft, VALID)
    assert (again.status_code, again.json()["id"]) == (200, first["id"])
    response = await request_import(owner, draft, WITH_ERRORS)
    assert (response.status_code, error_code(response)) == (409, "event_already_published")


async def test_publishing_is_rejected_until_the_import_ends(worker, owner, draft):
    """I1。已有座位時也不可發布。"""
    await import_file(worker, owner, draft, VALID)
    job = await create_import(owner, draft, csv_file("A,R2,1"))
    path = f"/events/{draft['id']}/publish"
    response = await owner.client.post(path, json={"version": 1})
    assert (response.status_code, error_code(response)) == (409, "import_in_progress")
    assert response.json()["error"]["details"] == {"import_id": job["id"]}
    await run_task(worker, TASK_NAME)
    assert (await owner.client.post(path, json={"version": 1})).status_code == 200


# 失敗後的處理


async def test_job_that_never_finishes_is_abandoned(sql, worker, owner, draft):
    """I14、I15：每次都中途結束的 job 不會被無限接手，之後可重新上傳相同的檔案。"""
    job = await create_import(owner, draft, VALID)
    await sql.execute(
        "UPDATE import_jobs SET status = 'running', phase = 'validating', attempts = $1",
        MAX_ATTEMPTS - 1,
    )
    # 模擬第 5 次執行到一半：不影響資料，只留下次數
    await sql.execute("ALTER TABLE seats ADD CONSTRAINT broken CHECK (seat_number > 100)")
    try:
        with pytest.raises(Exception, match="broken"):
            await run_task(worker, TASK_NAME)
        assert (await get_import(owner, job))["status"] == "running"
        assert await run_task(worker, TASK_NAME)
    finally:
        await sql.execute("ALTER TABLE seats DROP CONSTRAINT broken")
    abandoned = await get_import(owner, job)
    assert (abandoned["status"], abandoned["failure_reason"]) == ("failed", "internal_error")
    assert await seats(sql) == []

    again = await import_file(worker, owner, draft, VALID)
    assert (again["status"], again["imported_count"]) == ("succeeded", 3)
    assert again["id"] != job["id"]


@pytest.mark.parametrize("error", [InvalidFileError, RuntimeError])
async def test_failed_parsing_releases_the_file(worker, owner, draft, monkeypatch, error):
    """檔案內容最多 20MB。例外若與區域變數互相參照，須等到垃圾回收才會釋放，而大型的 bytes

    不會觸發回收，連續執行多個無法解析的檔案後就會達到記憶體上限。
    """

    class Marker:
        pass

    markers = []

    def broken_parse(*_):
        # 與檔案內容相同，由解析的 frame 持有
        marker = Marker()
        markers.append(weakref.ref(marker))
        raise error("broken")

    monkeypatch.setattr(jobs, "parse_file", broken_parse)
    await create_import(owner, draft, VALID)
    gc.disable()
    try:
        with contextlib.suppress(RuntimeError):
            await run_task(worker, TASK_NAME)
        assert [marker() for marker in markers] == [None]
    finally:
        gc.enable()


async def test_seats_are_not_added_to_a_published_event(sql, worker, owner, draft):
    """正常情況下由 I1 避免。即使活動仍被發布，也不可寫入座位。"""
    await create_import(owner, draft, VALID)
    await sql.execute("UPDATE events SET status = 'published'")
    with pytest.raises(Exception, match="published"):
        await run_task(worker, TASK_NAME)
    assert await seats(sql) == []


# 上傳的檢查


@pytest.mark.parametrize(
    ("options", "field"),
    [
        ({"files": {"file": ("seats.txt", VALID)}}, "file"),
        ({"files": {"file": ("seats", VALID)}}, "file"),
        ({"files": {"file": ("a" * 256 + ".csv", VALID)}}, "file"),
        ({"files": {"file": (None, VALID)}}, "file"),
        ({"files": {"other": ("seats.csv", VALID)}}, "other"),
        ({"files": [("file", ("a.csv", VALID)), ("file", ("b.csv", VALID))]}, "file"),
        ({"files": {"file": ("a.csv", VALID)}, "data": {"mode": "replace"}}, "mode"),
        ({"files": {"file": ("a.csv", VALID)}, "data": {"mode": ""}}, "mode"),
        ({"files": {"file": ("a.csv", VALID)}, "data": {"Mode": "skip_invalid"}}, "Mode"),
        ({"json": {}}, "file"),
        ({}, "file"),
    ],
)
async def test_invalid_uploads(sql, owner, draft, options, field):
    response = await owner.client.post(f"/events/{draft['id']}/imports", **options)
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    [problem] = response.json()["error"]["details"]["fields"]
    assert problem["field"] == field
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 0


@pytest.mark.parametrize("name", ["座位　表.csv", "座位\u00a0表.csv", "seats (1).csv"])
async def test_file_names_may_contain_any_spaces(owner, draft, name):
    assert (await create_import(owner, draft, VALID, name=name))["file_name"] == name


async def test_concurrent_uploads_are_limited(api, sql, owner, draft, monkeypatch):
    """沒有上限時，大量同時上傳會讓 API 超過記憶體上限。達到上限時不接收內容。"""
    monkeypatch.setattr(uploads, "MAX_CONCURRENT_UPLOADS", 1)
    other = await create_draft(api, owner)
    with pause_at(Checkpoint.IMPORT_CREATE_LOCKED) as gate:
        first = asyncio.create_task(request_import(owner, draft, VALID))
        await gate.reached()
        rejected = await request_import(owner, other, VALID)
        assert (rejected.status_code, error_code(rejected)) == (429, "too_many_uploads")
        gate.release()
        assert (await first).status_code == 202
    # 不可記為錯誤，否則一位使用者大量上傳就會觸發系統錯誤率的告警（M2）
    await api.runtime.logs.flush()
    level = await sql.fetchval(
        "SELECT level FROM service_logs WHERE payload ->> 'error_code' = 'too_many_uploads'"
    )
    assert level == "info"
    # 失敗的上傳也必須歸還名額
    for _ in range(2):
        invalid = await request_import(owner, other, VALID, name="seats.txt")
        assert invalid.status_code == 422
    await create_import(owner, other, VALID)


@pytest.mark.parametrize("content", [b"", b"x", b"--b\r\nX: y\r\n\r\nz\r\n--b--\r\n"])
async def test_malformed_multipart(owner, draft, content):
    response = await owner.client.post(
        f"/events/{draft['id']}/imports",
        content=content,
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )
    assert response.status_code in (400, 422)
    assert error_code(response) in ("bad_request", "validation_failed")


async def test_file_size_limit_is_exact(sql, owner, draft):
    """剛好 20MB 可以上傳，多 1 byte 則拒絕。"""
    content = (HEADER.encode() + b"\n" * MAX_FILE_BYTES)[:MAX_FILE_BYTES]
    await create_import(owner, draft, content)
    saved = await sql.fetchrow(
        "SELECT sum(octet_length(data)), max(octet_length(data)) FROM import_chunks"
    )
    assert tuple(saved) == (MAX_FILE_BYTES, 1024 * 1024)

    too_large = await request_import(owner, draft, content + b"\n")
    assert (too_large.status_code, error_code(too_large)) == (413, "file_too_large")
    assert too_large.json()["error"]["details"] == {"max_bytes": MAX_FILE_BYTES}


@pytest.mark.parametrize("declares_length", [True, False])
async def test_oversized_body_is_rejected_before_it_is_received(owner, draft, declares_length):
    sent = 0

    async def body():
        nonlocal sent
        yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
        while sent < 3 * MAX_BODY_BYTES:
            sent += 1024 * 1024
            yield b"x" * 1024 * 1024

    headers = {"Content-Type": "multipart/form-data; boundary=b"}
    if declares_length:
        headers["Content-Length"] = str(3 * MAX_BODY_BYTES)
    async with owner.client.stream(
        "POST", f"/events/{draft['id']}/imports", content=body(), headers=headers
    ) as response:
        await response.aread()
    assert (response.status_code, error_code(response)) == (413, "file_too_large")
    # 已知長度時完全不接收，否則超過上限就停止
    assert sent <= (0 if declares_length else MAX_BODY_BYTES + 1024 * 1024)


# 查詢與權限


async def test_list_is_paginated_from_new_to_old(sql, worker, owner, draft):
    jobs = [await import_file(worker, owner, draft, csv_file(f"A,R1,{n}")) for n in range(1, 4)]
    path = f"/events/{draft['id']}/imports"
    first = (await owner.client.get(path, params={"limit": 2})).json()
    assert [item["id"] for item in first["items"]] == [jobs[2]["id"], jobs[1]["id"]]
    expected = {key: value for key, value in jobs[2].items() if key != "errors"}
    assert first["items"][0] == expected
    second = (
        await owner.client.get(path, params={"limit": 2, "cursor": first["next_cursor"]})
    ).json()
    assert [item["id"] for item in second["items"]] == [jobs[0]["id"]]
    assert second["next_cursor"] is None
    invalid = await owner.client.get(path, params={"cursor": "x"})
    assert (invalid.status_code, error_code(invalid)) == (422, "validation_failed")


async def test_error_report_contains_every_error(monkeypatch, worker, owner, draft):
    """畫面只顯示前 100 筆，報告包含全部（I11）。"""
    monkeypatch.setattr(service, "REPORT_PAGE_SIZE", 100)
    job = await create_import(owner, draft, csv_file("A,R1,1", *seat_rows(300, zone="=Z")))
    path = f"/events/{draft['id']}/imports/{job['id']}/errors.csv"
    not_ready = await owner.client.get(path)
    assert (not_ready.status_code, error_code(not_ready)) == (409, "job_not_ready")
    assert not_ready.json()["error"]["details"] == {"status": "pending"}

    await run_task(worker, TASK_NAME)
    finished = await get_import(owner, job)
    assert (finished["error_count"], len(finished["errors"])) == (300, 100)
    assert [error["row"] for error in finished["errors"]] == list(range(3, 103))

    response = await owner.client.get(path)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert response.headers["Content-Disposition"] == (
        f'attachment; filename="import-{job["id"]}-errors.csv"'
    )
    assert response.content.startswith(b"\xef\xbb\xbfrow,reason,message\r\n")
    header, *rows = csv.reader(io.StringIO(response.content.decode("utf-8-sig")))
    assert header == ["row", "reason", "message"]
    assert [int(row[0]) for row in rows] == list(range(3, 303))
    assert rows[0][1:] == ["unknown_zone", "區域 =Z 不屬於此活動"]


async def test_error_report_without_errors_only_has_the_header(worker, owner, draft):
    job = await import_file(worker, owner, draft, VALID)
    response = await owner.client.get(f"/events/{draft['id']}/imports/{job['id']}/errors.csv")
    assert response.content == b"\xef\xbb\xbfrow,reason,message\r\n"


def endpoints(event, import_id) -> list[tuple[str, str]]:
    path = f"/events/{event['id']}/imports"
    return [
        ("POST", path),
        ("GET", path),
        ("GET", f"{path}/{import_id}"),
        ("GET", f"{path}/{import_id}/errors.csv"),
    ]


async def outcomes(account, event, import_id) -> set[tuple[int, str]]:
    results = set()
    for method, path in endpoints(event, import_id):
        files = {"file": ("seats.csv", csv_file("A,R7,7"))} if method == "POST" else None
        response = await account.client.request(method, path, files=files)
        results.add((response.status_code, error_code(response)))
    return results


async def test_only_the_owner_and_admins_have_access(api, sql, worker, owner, draft):
    job = await import_file(worker, owner, draft, VALID)
    other = await sign_in(api)
    # 不可得知其他人的草稿存在
    assert await outcomes(other, draft, job["id"]) == {(404, "not_found")}
    admin = await sign_in(api, Role.ADMIN)
    assert (await get_import(admin, job))["id"] == job["id"]
    await create_import(admin, draft, csv_file("A,R8,8"))
    await run_task(worker, TASK_NAME)

    published = await owner.client.post(f"/events/{draft['id']}/publish", json={"version": 1})
    assert published.status_code == 200
    assert await outcomes(other, draft, job["id"]) == {(403, "forbidden")}
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 2


async def test_owner_changed_to_viewer_loses_access(api, worker, owner, draft):
    job = await import_file(worker, owner, draft, VALID)
    async with api.runtime.db.transaction() as connection:
        await set_role(connection, owner.user.id, Role.VIEWER)
    viewer = type(owner)(owner.user, await log_in(api, owner.user))
    assert await outcomes(viewer, draft, job["id"]) == {(403, "forbidden")}


async def test_jobs_of_other_events_cannot_be_read_through_an_own_event(api, worker, owner, draft):
    job = await import_file(worker, owner, draft, WITH_ERRORS)
    attacker = await sign_in(api)
    for own in (await create_draft(api, attacker), await create_published(api, attacker)):
        for method, path in endpoints(own, job["id"])[2:]:
            response = await attacker.client.request(method, path)
            assert (response.status_code, error_code(response)) == (404, "not_found")
        listed = await attacker.client.get(f"/events/{own['id']}/imports")
        assert listed.json() == {"items": [], "next_cursor": None}


async def test_openapi_describes_the_upload(api):
    schema = (await api.client.get("/openapi.json")).json()
    operation = schema["paths"]["/api/v1/events/{event_id}/imports"]["post"]
    form = operation["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert set(form["properties"]) == {"file", "mode"}
    assert {"200", "202", "401", "403", "404", "409", "413", "422", "429"} <= set(
        operation["responses"]
    )
    assert "duplicate_in_file" in json.dumps(schema["components"]["schemas"])
