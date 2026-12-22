"""活動的建立、讀取與發布（E1～E11 中目前可檢查的部分）。"""

import json
from datetime import datetime, timedelta

import asyncpg
import pytest
import time_machine

from app.modules.auth.roles import Role
from tests.support.accounts import log_in, sign_in
from tests.support.api import error_code
from tests.support.events import create_draft, create_published, event_request


def fields(response) -> list[str]:
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    problems = response.json()["error"]["details"]["fields"]
    assert all(problem["message"] for problem in problems)
    return [problem["field"] for problem in problems]


async def publish(client, event, version=None):
    return await client.post(
        f"/events/{event['id']}/publish",
        json={"version": event["version"] if version is None else version},
    )


# 建立


async def test_create_returns_the_documented_content(api, sql):
    owner = await sign_in(api)
    request = event_request(
        title="  冬日星光演唱會 ",
        sale_starts_at="2026-12-24T12:00:00+08:00",
        sale_ends_at="2026-12-31T10:00:00Z",
        # 依建立時的順序回傳，不依代碼排序
        zones=[{"zone_code": "B", "price": 3600}, {"zone_code": "A", "price": 4800}],
    )
    response = await owner.client.post("/events", json=request)
    assert response.status_code == 201
    event = response.json()
    for name in ("created_at", "server_time"):
        assert event[name].endswith("Z")
    assert event.pop("server_time") >= event.pop("created_at")
    assert event == {
        "id": event["id"],
        "title": "冬日星光演唱會",
        "description": "第一行\n第二行",
        "category": "演唱會",
        "venue": "範例體育館",
        "status": "draft",
        "sale_status": "not_published",
        "sale_starts_at": "2026-12-24T04:00:00Z",
        "sale_ends_at": "2026-12-31T10:00:00Z",
        "zones": [{"zone_code": "B", "price": 3600}, {"zone_code": "A", "price": 4800}],
        "version": 1,
        "created_by": owner.user.id,
    }
    again = (await owner.client.get(f"/events/{event['id']}")).json()
    assert {key: again[key] for key in event} == event


async def test_description_is_optional(api):
    owner = await sign_in(api)
    request = event_request()
    del request["description"]
    response = await owner.client.post("/events", json=request)
    assert (response.status_code, response.json()["description"]) == (201, "")


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"title": "   "}, "title"),
        ({"title": "a" * 201}, "title"),
        ({"title": "第一行\n第二行"}, "title"),
        ({"title": "a\x00"}, "title"),
        ({"title": "a\x7f"}, "title"),
        ({"title": "a\x85b"}, "title"),
        ({"title": 1}, "title"),
        ({"description": "a\x00"}, "description"),
        ({"description": "a" * 5001}, "description"),
        ({"category": ""}, "category"),
        ({"category": "a" * 51}, "category"),
        ({"venue": None}, "venue"),
        ({"venue": "a" * 201}, "venue"),
        ({"sale_starts_at": "2026-12-24T12:00:00"}, "sale_starts_at"),
        ({"sale_starts_at": "2026-12-24"}, "sale_starts_at"),
        ({"sale_starts_at": 1_766_000_000}, "sale_starts_at"),
        ({"sale_starts_at": "1766000000"}, "sale_starts_at"),
        ({"sale_starts_at": "0001-01-01T00:00:00+08:00"}, "sale_starts_at"),
        ({"sale_ends_at": "9999-12-31T23:59:59-08:00"}, "sale_ends_at"),
        ({"sale_ends_at": "2020-01-01T00:00:00Z"}, "sale_ends_at"),
        ({"zones": []}, "zones"),
        ({"zones": [{"zone_code": f"{n}", "price": 1} for n in range(101)]}, "zones"),
        ({"zones": [{"zone_code": "A", "price": 1}, {"zone_code": " A", "price": 2}]}, "zones"),
        ({"zones": [{"zone_code": "A"}]}, "zones.0.price"),
        ({"zones": [{"zone_code": "A", "price": -1}]}, "zones.0.price"),
        ({"zones": [{"zone_code": "A", "price": 10_000_001}]}, "zones.0.price"),
        ({"zones": [{"zone_code": "A", "price": 1.5}]}, "zones.0.price"),
        ({"zones": [{"zone_code": "A", "price": "100"}]}, "zones.0.price"),
        ({"zones": [{"zone_code": "A", "price": True}]}, "zones.0.price"),
        ({"zones": [{"zone_code": "", "price": 1}]}, "zones.0.zone_code"),
        ({"zones": [{"zone_code": "a" * 21, "price": 1}]}, "zones.0.zone_code"),
        ({"status": "published"}, "status"),
        ({"created_by": 1}, "created_by"),
    ],
)
async def test_invalid_content(api, sql, change, field):
    owner = await sign_in(api)
    response = await owner.client.post("/events", json=event_request(**change))
    assert fields(response) == [field]
    assert await sql.fetchval("SELECT count(*) FROM events") == 0


async def test_every_missing_field_is_reported(api):
    owner = await sign_in(api)
    response = await owner.client.post("/events", json={})
    assert set(fields(response)) == {
        "title", "category", "venue", "sale_starts_at", "sale_ends_at", "zones"
    }  # fmt: skip


async def test_end_must_be_after_start(api):
    owner = await sign_in(api)
    same = "2026-12-24T04:00:00Z"
    response = await owner.client.post(
        "/events", json=event_request(sale_starts_at=same, sale_ends_at=same)
    )
    assert fields(response) == ["sale_ends_at"]


# 可見性


async def test_who_can_see_an_event(api):
    owner, admin = await sign_in(api), await sign_in(api, Role.ADMIN)
    other, viewer = await sign_in(api), await sign_in(api, Role.VIEWER)
    draft = await create_draft(api, owner)
    published = await create_published(api, owner)

    async def status_codes(event):
        path = f"/events/{event['id']}"
        return [
            (await account.client.get(path)).status_code
            for account in (owner, admin, other, viewer)
        ]

    # 草稿只有建立者與 Admin 看得到（E5）
    assert await status_codes(draft) == [200, 200, 404, 404]
    assert await status_codes(published) == [200, 200, 200, 200]


async def test_hidden_draft_looks_the_same_as_a_missing_event(api):
    owner, other = await sign_in(api), await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    for method, suffix, body in [("GET", "", None), ("POST", "/publish", {"version": 1})]:
        answers = []
        for event_id in (draft["id"], 999_999_999):
            response = await other.client.request(method, f"/events/{event_id}{suffix}", json=body)
            answers.append((response.status_code, error_code(response)))
        assert answers == [(404, "not_found")] * 2


async def test_creator_changed_to_viewer_loses_access_to_drafts(api, sql):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    await sql.execute("UPDATE users SET role = 'viewer' WHERE id = $1", owner.user.id)
    client = await log_in(api, owner.user)
    assert (await client.get(f"/events/{draft['id']}")).status_code == 404
    response = await publish(client, draft)
    assert (response.status_code, error_code(response)) == (403, "forbidden")


@pytest.mark.parametrize("event_id", ["0", "-1", "abc", "1.5", str(2**63), "9" * 30])
async def test_invalid_event_id(api, event_id):
    owner = await sign_in(api)
    assert fields(await owner.client.get(f"/events/{event_id}")) == ["event_id"]


# 發布


@pytest.mark.parametrize("role", [Role.USER, Role.ADMIN])
async def test_creator_or_admin_can_publish(api, role):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    publisher = owner if role is Role.USER else await sign_in(api, role)
    response = await publish(publisher.client, draft)
    assert response.status_code == 200
    event = response.json()
    assert (event["status"], event["sale_status"]) == ("published", "on_sale")
    # 發布後 version 增加，其餘內容不變
    assert event["version"] == draft["version"] + 1
    changed = {"status", "sale_status", "version", "server_time"}
    assert {k: event[k] for k in event.keys() - changed} == {
        k: draft[k] for k in draft.keys() - changed
    }


async def test_others_cannot_publish_a_visible_event(api):
    owner, other = await sign_in(api), await sign_in(api)
    event = await create_published(api, owner)
    response = await publish(other.client, event)
    assert (response.status_code, error_code(response)) == (403, "forbidden")


async def test_publishing_again_changes_nothing(api):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    first = await publish(owner.client, draft)
    # 沒有收到回應而重送時，帶的仍是發布前的 version
    second = await publish(owner.client, draft)
    assert (second.status_code, second.json()["version"]) == (200, first.json()["version"])


async def test_event_without_seats_cannot_be_published(api):
    owner = await sign_in(api)
    # 另一個活動有座位，不應影響判斷
    await create_draft(api, owner, seats=1)
    draft = await create_draft(api, owner)
    response = await publish(owner.client, draft)
    assert (response.status_code, error_code(response)) == (409, "event_has_no_seats")
    assert (await owner.client.get(f"/events/{draft['id']}")).json()["status"] == "draft"


async def test_outdated_version_cannot_be_published(api, sql):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    await sql.execute("UPDATE events SET version = 5, title = '其他人修改的標題'")
    response = await publish(owner.client, draft)
    assert (response.status_code, error_code(response)) == (409, "version_conflict")
    assert response.json()["error"]["details"] == {"current_version": 5}
    assert (await publish(owner.client, draft, version=5)).status_code == 200


@pytest.mark.parametrize("body", [{}, {"version": None}, {"version": "1"}, {"version": 0}])
async def test_version_is_required_to_publish(api, body):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    response = await owner.client.post(f"/events/{draft['id']}/publish", json=body)
    assert fields(response) == ["version"]


@pytest.mark.parametrize("hours", [-1, 0, 1])
async def test_draft_with_ended_sale_period_cannot_be_published(api, sql, hours):
    """E11。以資料庫時間判斷，應用程式的時鐘偏移一小時，結果必須不變。"""
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        await sql.execute("UPDATE events SET sale_ends_at = now() - interval '1 second'")
        response = await publish(owner.client, draft)
        assert (response.status_code, error_code(response)) == (409, "sale_period_ended")

        await sql.execute("UPDATE events SET sale_ends_at = now() + interval '1 minute'")
        assert (await publish(owner.client, draft)).status_code == 200


async def test_publish_conditions_are_checked_in_the_documented_order(api, sql):
    """同時不符合多項時，依 docs/API.md「發布」的順序回覆第一項。"""
    owner, other = await sign_in(api), await sign_in(api)
    draft = await create_draft(api, owner)
    await sql.execute("UPDATE events SET sale_ends_at = now(), version = 2")

    async def outcome(version: int) -> str:
        return error_code(await publish(owner.client, draft, version))

    assert error_code(await publish(other.client, draft, version=1)) == "not_found"
    assert await outcome(version=1) == "version_conflict"
    assert await outcome(version=2) == "sale_period_ended"
    await sql.execute("UPDATE events SET sale_ends_at = now() + interval '1 hour'")
    assert await outcome(version=2) == "event_has_no_seats"


async def test_event_can_be_published_before_the_sale_starts(api):
    owner = await sign_in(api)
    request = event_request()
    starts_at = datetime.fromisoformat(request["sale_ends_at"]) - timedelta(hours=1)
    event = await create_published(api, owner, sale_starts_at=starts_at.isoformat())
    assert event["sale_status"] == "not_started"


# 售票狀態


@pytest.mark.parametrize("hours", [-1, 0, 1])
@pytest.mark.parametrize(
    ("starts", "ends", "expected"),
    [
        ("-1 minute", "1 minute", "on_sale"),
        ("1 minute", "2 minutes", "not_started"),
        ("-2 minutes", "-1 minute", "ended"),
        # 尚未開賣就提前結束售票（E3），結束早於開始
        ("1 minute", "-1 minute", "ended"),
    ],
)
async def test_sale_status_uses_the_database_clock(api, sql, starts, ends, expected, hours):
    owner = await sign_in(api)
    draft, published = await create_draft(api, owner), await create_published(api, owner)
    await sql.execute(
        "UPDATE events SET sale_starts_at = now() + $1::text::interval,"
        " sale_ends_at = now() + $2::text::interval",
        starts,
        ends,
    )
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now + timedelta(hours=hours), tick=True):
        event = (await owner.client.get(f"/events/{published['id']}")).json()
        assert event["sale_status"] == expected
        # server_time 也取自資料庫，供前端校正倒數（E10）
        assert abs(datetime.fromisoformat(event["server_time"]) - now) < timedelta(minutes=1)
        event = (await owner.client.get(f"/events/{draft['id']}")).json()
        assert event["sale_status"] == "not_published"


# 資料庫的限制


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE seats SET status = 'held'",
        "UPDATE seats SET order_id = 1",
        "UPDATE seats SET status = 'unknown', order_id = 1",
        "UPDATE seats SET seat_number = 0",
        "UPDATE event_zones SET price = -1",
        "UPDATE events SET status = 'closed'",
    ],
)
async def test_inconsistent_data_is_rejected_by_the_database(api, sql, statement):
    await create_draft(api, await sign_in(api), seats=1)
    with pytest.raises(asyncpg.CheckViolationError):
        await sql.execute(statement)


async def test_zone_codes_are_unique_within_an_event(api, sql):
    owner = await sign_in(api)
    # 不同活動可以使用相同的代碼
    await create_draft(api, owner)
    await create_draft(api, owner)
    with pytest.raises(asyncpg.UniqueViolationError):
        await sql.execute("UPDATE event_zones SET zone_code = 'A'")


async def test_seat_must_belong_to_the_event_of_its_zone(api, sql):
    owner = await sign_in(api)
    first, second = await create_draft(api, owner), await create_draft(api, owner)
    insert = """
        INSERT INTO seats (event_id, zone_id, row_label, seat_number)
        SELECT $1, min(id), '1', 1 FROM event_zones WHERE event_id = $2
    """
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await sql.execute(insert, first["id"], second["id"])
    await sql.execute(insert, first["id"], first["id"])
    with pytest.raises(asyncpg.UniqueViolationError):
        await sql.execute(insert, first["id"], first["id"])


# 日誌


async def test_operations_are_logged_with_request_id(api, sql):
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    await owner.client.post(
        f"/events/{draft['id']}/publish", json={"version": 1}, headers={"X-Request-ID": "req-1"}
    )
    await api.runtime.logs.flush()
    payload = await sql.fetchval(
        "SELECT payload FROM service_logs WHERE request_id = 'req-1' AND event = 'event_published'"
    )
    assert json.loads(payload) == {"event_id": draft["id"], "version": 2}


async def test_only_the_actual_publishing_is_logged(api, sql):
    """重送時沒有發布任何內容，若仍記錄，以日誌統計發布次數就會重複計算。"""
    owner = await sign_in(api)
    draft = await create_draft(api, owner, seats=1)
    for _ in range(3):
        assert (await publish(owner.client, draft)).status_code == 200
    await api.runtime.logs.flush()
    assert (
        await sql.fetchval("SELECT count(*) FROM service_logs WHERE event = 'event_published'") == 1
    )
