"""活動的修改、提前結束售票與刪除（E1、E3、E4、E9、E14～E17、I2）。"""

import json
from datetime import UTC, datetime, timedelta

import pytest
import time_machine

from app.modules.auth.roles import Role
from tests.support.accounts import Account, sign_in
from tests.support.api import error_code
from tests.support.events import create_draft, create_published
from tests.support.imports import create_import, csv_file, import_file
from tests.support.orders import (
    cancel_order,
    let_hold_expire,
    outcome,
    place_order,
    request_order,
)
from tests.support.payments import FakePaymentGateway, pay, request_payment, use_gateway
from tests.support.worker import run_task, running_worker

DAY = timedelta(days=1)


@pytest.fixture
async def owner(api):
    return await sign_in(api)


@pytest.fixture
async def admin(api):
    return await sign_in(api, Role.ADMIN)


@pytest.fixture
async def worker(database_url):
    async with running_worker(database_url) as runtime:
        yield runtime


async def patch(account: Account, event, **changes):
    """沒有指定 version 時，使用取得活動當時的值。"""
    body = {"version": event["version"]} | changes
    return await account.client.patch(f"/events/{event['id']}", json=body)


async def end_sale(account: Account, event):
    return await account.client.post(f"/admin/events/{event['id']}/end-sale")


async def delete(account: Account, event):
    return await account.client.delete(f"/events/{event['id']}")


async def current(account: Account, event):
    response = await account.client.get(f"/events/{event['id']}")
    assert response.status_code == 200, response.text
    return without_clock(response.json())


def without_clock(event):
    return {name: value for name, value in event.items() if name != "server_time"}


def fields(response) -> list[str]:
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    problems = response.json()["error"]["details"]["fields"]
    assert all(problem["message"] for problem in problems)
    return [problem["field"] for problem in problems]


def rejection(response) -> tuple[str, dict]:
    assert response.status_code == 409, response.text
    return error_code(response), response.json()["error"]["details"]


async def logged(api, sql, name: str) -> list[dict]:
    await api.runtime.logs.flush()
    rows = await sql.fetch(
        "SELECT payload FROM service_logs WHERE event = $1 ORDER BY logged_at", name
    )
    return [json.loads(row["payload"]) for row in rows]


# 修改


async def test_only_the_provided_fields_change(api, owner):
    draft = await create_draft(api, owner)
    response = await patch(owner, draft, title="  新的標題 ", description="")
    assert response.status_code == 200
    updated = response.json()
    assert updated["server_time"] >= draft["server_time"]
    changes = {"title": "新的標題", "description": "", "version": draft["version"] + 1}
    assert without_clock(updated) == without_clock(draft) | changes
    assert await current(owner, draft) == without_clock(updated)


async def test_every_field_of_a_draft_can_change(api, owner):
    draft = await create_draft(api, owner)
    changes = {
        "title": "新的標題",
        "description": "新的描述",
        "category": "展覽",
        "venue": "新的場地",
        # 新的售票期間完全在原本的之後，兩者必須一起比較
        "sale_starts_at": "2030-01-01T00:00:00Z",
        "sale_ends_at": "2030-01-02T00:00:00Z",
        "zones": [{"zone_code": "C", "price": 1}],
    }
    response = await patch(owner, draft, **changes)
    assert response.status_code == 200
    assert without_clock(response.json()) == without_clock(draft) | changes | {"version": 2}


async def test_creator_and_admin_can_update(api, owner, admin):
    draft = await create_draft(api, owner)
    assert (await patch(owner, draft, title="第一次")).status_code == 200
    response = await patch(admin, draft, version=2, title="第二次")
    # Admin 修改後，建立者不變
    assert (response.status_code, response.json()["created_by"]) == (200, owner.user.id)


@pytest.mark.parametrize("operation", [patch, delete])
async def test_others_cannot_change_an_event(api, sql, owner, operation):
    other = await sign_in(api)
    draft, published = await create_draft(api, owner), await create_published(api, owner)
    options = {"title": "其他人"} if operation is patch else {}
    response = await operation(other, published, **options)
    assert (response.status_code, error_code(response)) == (403, "forbidden")
    # 他人的草稿與不存在的活動無法分辨
    for event in (draft, draft | {"id": 999_999_999}):
        response = await operation(other, event, **options)
        assert (response.status_code, error_code(response)) == (404, "not_found")
    assert await sql.fetchval("SELECT count(*) FROM events WHERE title <> '其他人'") == 2


@pytest.mark.parametrize("version", [None, "1", 0, 1.5])
async def test_version_is_required_to_update(api, owner, version):
    draft = await create_draft(api, owner)
    assert fields(await patch(owner, draft, title="標題", version=version)) == ["version"]
    response = await owner.client.patch(f"/events/{draft['id']}", json={"title": "標題"})
    assert fields(response) == ["version"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({}, "body"),
        ({"title": " "}, "title"),
        ({"title": None}, "title"),
        ({"description": None}, "description"),
        ({"category": None}, "category"),
        ({"venue": None}, "venue"),
        ({"sale_starts_at": None}, "sale_starts_at"),
        ({"sale_ends_at": None}, "sale_ends_at"),
        ({"zones": None}, "zones"),
        ({"zones": []}, "zones"),
        ({"zones": [{"zone_code": "A", "price": 1}, {"zone_code": "A", "price": 2}]}, "zones"),
        ({"status": "published"}, "status"),
        (
            {"sale_starts_at": "2030-01-01T00:00:00Z", "sale_ends_at": "2030-01-01T00:00:00Z"},
            "sale_ends_at",
        ),
    ],
)
async def test_invalid_changes(api, owner, changes, field):
    draft = await create_draft(api, owner)
    assert fields(await patch(owner, draft, **changes)) == [field]
    assert await current(owner, draft) == without_clock(draft)


async def test_single_time_is_compared_with_the_existing_one(api, owner):
    draft = await create_draft(api, owner)
    starts_at, ends_at = draft["sale_starts_at"], draft["sale_ends_at"]
    assert fields(await patch(owner, draft, sale_starts_at=ends_at)) == ["sale_starts_at"]
    assert fields(await patch(owner, draft, sale_ends_at=starts_at)) == ["sale_ends_at"]
    earlier = (datetime.fromisoformat(starts_at) - DAY).isoformat()
    assert (await patch(owner, draft, sale_starts_at=earlier)).status_code == 200


async def test_outdated_version_is_rejected(api, owner):
    """同時開啟編輯畫面的兩人，後儲存的一方不可覆蓋前一人的內容。"""
    draft = await create_draft(api, owner)
    first = await patch(owner, draft, title="先儲存")
    second = await patch(owner, draft, venue="後儲存")
    assert rejection(second) == ("version_conflict", {"current_version": 2})
    assert await current(owner, draft) == without_clock(first.json())


@pytest.mark.parametrize("field", ["title", "description", "category", "venue"])
async def test_text_can_change_after_publishing(api, owner, field):
    event = await create_published(api, owner)
    response = await patch(owner, event, **{field: "修改後"})
    assert (response.status_code, response.json()[field]) == (200, "修改後")


@pytest.mark.parametrize("field", ["zones", "sale_starts_at", "sale_ends_at"])
async def test_price_and_time_are_fixed_after_publishing(api, owner, field):
    """E1。即使內容相同也拒絕，同時提供的標題也不可單獨生效。"""
    event = await create_published(api, owner)
    response = await patch(owner, event, title="新的標題", **{field: event[field]})
    assert rejection(response) == ("event_already_published", {})
    assert await current(owner, event) == without_clock(event)


async def test_event_ended_before_the_sale_started_can_still_be_edited(api, owner, admin):
    """此時結束早於開始（E3），不可因此拒絕修改標題。"""
    starts_at = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    event = await create_published(api, owner, sale_starts_at=starts_at)
    ended = (await end_sale(admin, event)).json()
    assert (await patch(owner, ended, title="已取消")).status_code == 200


# 修改區域


async def test_zones_are_matched_by_code(api, sql, owner):
    """相同代碼視為同一個區域：座位與順序不變，只更新價格。新的區域排在最後（E14）。"""
    draft = await create_draft(api, owner, seats=2)
    zones = [
        {"zone_code": "NEW", "price": 500},
        {"zone_code": "a", "price": 100},
        {"zone_code": "A", "price": 5000},
    ]
    response = await patch(owner, draft, zones=zones)
    assert response.status_code == 200
    assert response.json()["zones"] == [zones[2], zones[0], zones[1]]
    remaining = await sql.fetchval(
        "SELECT count(*) FROM seats JOIN event_zones ON event_zones.id = zone_id"
        " WHERE zone_code = 'A'"
    )
    assert remaining == 2


@pytest.mark.parametrize("code", [None, "A1", "a"])
async def test_zone_with_seats_cannot_be_removed(api, sql, owner, code):
    """變更代碼視為移除後新增，因此同樣拒絕。"""
    draft = await create_draft(api, owner, seats=1)
    zones = [{"zone_code": "B", "price": 1}]
    if code is not None:
        zones.append({"zone_code": code, "price": 4800})
    response = await patch(owner, draft, title="新的標題", zones=zones)
    assert rejection(response) == ("zone_has_seats", {})
    assert await current(owner, draft) == without_clock(draft)
    assert await sql.fetchval("SELECT count(*) FROM seats") == 1


async def test_seats_of_other_events_do_not_matter(api, owner):
    other, draft = await create_draft(api, owner, seats=1), await create_draft(api, owner)
    response = await patch(owner, draft, zones=[{"zone_code": "B", "price": 1}])
    assert response.status_code == 200
    # 其他活動相同代碼的區域不受影響
    assert await current(owner, other) == without_clock(other)


async def test_only_zones_are_locked_during_an_import(api, owner, worker):
    """I2。匯入執行中仍可修改其他欄位，結束後才可修改區域。"""
    draft = await create_draft(api, owner)
    job = await create_import(owner, draft, csv_file("A,R1,1"))
    changed = await patch(owner, draft, title="新的標題", sale_ends_at="2031-01-01T00:00:00Z")
    assert changed.status_code == 200
    zones = [{"zone_code": "A", "price": 1}]
    response = await patch(owner, changed.json(), zones=zones)
    assert rejection(response) == ("import_in_progress", {"import_id": job["id"]})
    assert await run_task(worker, "import_seats")
    assert (await patch(owner, changed.json(), zones=zones)).status_code == 200


async def test_update_conditions_are_checked_in_the_documented_order(api, sql, owner):
    """同時不符合多項時，依 E15 的順序回覆第一項。"""
    draft = await create_draft(api, owner, seats=1)
    await create_import(owner, draft, csv_file("A,R1,1"))
    wrong = {"zones": [{"zone_code": "B", "price": 1}], "sale_ends_at": draft["sale_starts_at"]}

    await sql.execute("UPDATE events SET status = 'published', version = 5")
    assert rejection(await patch(owner, draft, **wrong))[0] == "event_already_published"
    await sql.execute("UPDATE events SET status = 'draft'")
    assert rejection(await patch(owner, draft, **wrong))[0] == "version_conflict"
    assert fields(await patch(owner, draft, version=5, **wrong)) == ["sale_ends_at"]
    del wrong["sale_ends_at"]
    assert rejection(await patch(owner, draft, version=5, **wrong))[0] == "import_in_progress"
    await sql.execute("DELETE FROM import_jobs")
    assert rejection(await patch(owner, draft, version=5, **wrong))[0] == "zone_has_seats"


# 提前結束售票


async def test_ending_the_sale_stops_new_orders(api, owner, admin):
    event = await create_published(api, owner)
    response = await end_sale(admin, event)
    assert response.status_code == 200
    ended = response.json()
    assert (ended["sale_status"], ended["version"]) == ("ended", event["version"] + 1)
    assert event["server_time"] < ended["sale_ends_at"] <= ended["server_time"]
    unchanged = {"sale_status", "sale_ends_at", "version", "server_time"}
    assert {k: v for k, v in ended.items() if k not in unchanged} == {
        k: v for k, v in event.items() if k not in unchanged
    }
    response = await request_order(await sign_in(api), event)
    assert rejection(response) == ("sale_not_open", {"reason": "ended"})


async def test_sale_can_end_before_it_starts(api, owner, admin):
    starts_at = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    event = await create_published(api, owner, sale_starts_at=starts_at)
    ended = (await end_sale(admin, event)).json()
    assert ended["sale_status"] == "ended"
    assert ended["sale_ends_at"] < ended["sale_starts_at"]


async def test_ending_again_changes_nothing(api, sql, owner, admin):
    event = await create_published(api, owner)
    first = (await end_sale(admin, event)).json()
    for _ in range(2):
        response = await end_sale(admin, event)
        assert response.status_code == 200
        assert without_clock(response.json()) == without_clock(first)
    # 重送時沒有改變任何內容，因此只記錄一次
    assert await logged(api, sql, "event_sale_ended") == [{"event_id": event["id"], "version": 3}]


async def test_sale_that_ended_by_itself_keeps_its_time(api, sql, owner, admin):
    event = await create_published(api, owner)
    await sql.execute("UPDATE events SET sale_ends_at = now() - interval '1 hour'")
    before = await current(owner, event)
    assert without_clock((await end_sale(admin, event)).json()) == before


async def test_draft_has_no_sale_to_end(api, owner, admin):
    draft = await create_draft(api, owner)
    assert rejection(await end_sale(admin, draft)) == (
        "sale_not_open",
        {"reason": "not_published"},
    )
    assert await current(owner, draft) == without_clock(draft)


async def test_creator_cannot_end_the_sale(api, owner, admin):
    """E3 只限 Admin，即使是自己建立的活動。"""
    event = await create_published(api, owner)
    response = await end_sale(owner, event)
    assert (response.status_code, error_code(response)) == (403, "forbidden")
    response = await end_sale(admin, event | {"id": 999_999_999})
    assert (response.status_code, error_code(response)) == (404, "not_found")


@pytest.mark.parametrize("hours", [-1, 1])
async def test_sale_ends_at_the_database_time(api, sql, owner, admin, hours):
    """應用程式的時鐘偏移一小時，結束時間仍為資料庫的現在。"""
    event = await create_published(api, owner)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        ended = (await end_sale(admin, event)).json()
    assert ended["sale_status"] == "ended"
    assert abs(datetime.fromisoformat(ended["sale_ends_at"]) - now) < timedelta(minutes=1)


async def test_existing_orders_after_the_sale_is_ended(api, owner, admin):
    """E9：未付款的仍可付款或取消；已付款的只能由 Admin 取消。"""
    use_gateway(api, FakePaymentGateway())
    event = await create_published(api, owner)
    paid, unpaid, unwanted = [await place_order(owner, event) for _ in range(3)]
    await pay(owner, paid)
    await end_sale(admin, event)
    assert outcome(await request_payment(owner, unpaid)) == "202"
    assert outcome(await cancel_order(owner, unwanted)) == "200"
    assert outcome(await cancel_order(owner, paid)) == "cancellation_not_allowed"
    assert outcome(await cancel_order(admin, paid)) == "200"


# 刪除


async def test_draft_is_deleted_with_everything_in_it(api, sql, owner, worker):
    kept = await create_draft(api, owner, seats=1)
    draft = await create_draft(api, owner)
    await import_file(
        worker, owner, draft, csv_file("A,R1,1", "A,R1,2", "Z,R1,1"), mode="skip_invalid"
    )
    # 尚未清除的檔案內容也必須一起刪除
    await sql.execute(
        "INSERT INTO import_chunks (job_id, seq, data) SELECT id, 0, 'x' FROM import_jobs"
    )
    response = await delete(owner, draft)
    assert (response.status_code, response.content) == (204, b"")
    assert error_code(await owner.client.get(f"/events/{draft['id']}")) == "not_found"
    counts = {
        table: await sql.fetchval(f"SELECT count(*) FROM {table}")
        for table in (
            "events", "event_zones", "seats", "import_jobs", "import_chunks", "import_errors"
        )
    }  # fmt: skip
    # 只留下另一個活動的內容
    assert counts == {
        "events": 1,
        "event_zones": 2,
        "seats": 1,
        "import_jobs": 0,
        "import_chunks": 0,
        "import_errors": 0,
    }
    assert await current(owner, kept) == without_clock(kept)
    assert await logged(api, sql, "event_deleted") == [{"event_id": draft["id"]}]


async def test_published_event_without_orders_can_be_deleted(api, owner, admin):
    """E4 只看是否有過訂單，與是否發布無關。"""
    event = await create_published(api, owner)
    assert (await delete(admin, event)).status_code == 204


async def test_failed_purchase_does_not_prevent_deletion(api, owner):
    """沒有建立訂單的失敗結果會保存（B17），但不屬於訂單。"""
    event = await create_published(api, owner, seats=1)
    assert outcome(await request_order(owner, event, quantity=2)) == "seats_unavailable"
    assert (await delete(owner, event)).status_code == 204


@pytest.mark.parametrize("status", ["pending_payment", "cancelled", "expired"])
async def test_event_with_any_order_cannot_be_deleted(api, sql, owner, worker, status):
    """E4：已取消與逾時的訂單也必須保留。"""
    event = await create_published(api, owner)
    order = await place_order(owner, event)
    if status == "cancelled":
        assert (await cancel_order(owner, order)).status_code == 200
    elif status == "expired":
        await let_hold_expire(sql, order)
        await run_task(worker, "release_expired_orders")
    assert await sql.fetchval("SELECT status FROM orders") == status
    # 另一個沒有訂單的活動不受影響
    empty = await create_published(api, owner)
    assert rejection(await delete(owner, event)) == ("event_has_orders", {})
    assert (await current(owner, event))["id"] == event["id"]
    assert (await delete(owner, empty)).status_code == 204


async def test_event_cannot_be_deleted_during_an_import(api, owner, worker):
    draft = await create_draft(api, owner)
    job = await create_import(owner, draft, csv_file("A,R1,1"))
    assert rejection(await delete(owner, draft)) == (
        "import_in_progress",
        {"import_id": job["id"]},
    )
    assert await run_task(worker, "import_seats")
    assert (await delete(owner, draft)).status_code == 204


async def test_deleting_again_reports_not_found(api, owner):
    draft = await create_draft(api, owner)
    assert (await delete(owner, draft)).status_code == 204
    response = await delete(owner, draft)
    assert (response.status_code, error_code(response)) == (404, "not_found")
