"""座位配置與座位狀態的端點。即時連線見 test_seat_stream.py。"""

import asyncio

import pytest

from app.modules.auth.roles import Role
from app.modules.realtime.models import SeatLayout, SeatSnapshot
from tests.support.accounts import sign_in
from tests.support.api import error_code
from tests.support.events import create_draft, create_published
from tests.support.orders import cancel_order, place_order, seat_ids
from tests.support.worker import run_task, running_worker


@pytest.fixture
async def owner(api):
    return await sign_in(api)


async def add_seats(sql, event, zone: str, seats: list[tuple[str, int]]) -> None:
    for row_label, seat_number in seats:
        await sql.execute(
            """
            INSERT INTO seats (event_id, zone_id, row_label, seat_number)
            SELECT event_id, id, $3, $4 FROM event_zones WHERE event_id = $1 AND zone_code = $2
            """,
            event["id"],
            zone,
            row_label,
            seat_number,
        )


async def get_layout(account, event, **headers):
    return await account.client.get(f"/events/{event['id']}/seats/layout", headers=headers)


async def get_status(account, event):
    return await account.client.get(f"/events/{event['id']}/seats/status")


async def test_layout_lists_rows_naturally_and_seats_by_number(api, sql, owner):
    event = await create_draft(api, owner)
    # 刻意不依順序寫入，且號碼不連續
    seats = [("10", 3), ("2", 5), ("2", 1), ("A 排", 1), ("10", 20), ("2", 10)]
    await add_seats(sql, event, "A", seats)
    response = await get_layout(owner, event)
    assert response.status_code == 200
    layout = SeatLayout.model_validate(response.json())
    assert layout.event_id == event["id"]
    rows = {
        zone.zone_code: [
            (row.row_label, [seat.seat_number for seat in row.seats]) for row in zone.rows
        ]
        for zone in layout.zones
    }
    # 沒有座位的區域也要列出
    assert rows == {"A": [("2", [1, 5, 10]), ("10", [3, 20]), ("A 排", [1])], "B": []}
    listed = {
        seat.seat_id: (row.row_label, seat.seat_number)
        for row in layout.zones[0].rows
        for seat in row.seats
    }
    stored = await sql.fetch("SELECT id, row_label, seat_number FROM seats")
    assert listed == {row["id"]: (row["row_label"], row["seat_number"]) for row in stored}


async def test_published_layout_is_confirmed_by_etag(api, owner):
    event = await create_published(api, owner)
    first = await get_layout(owner, event)
    assert first.headers["Cache-Control"] == "private, no-cache"
    etag = first.headers["ETag"]
    for value in (etag, f"W/{etag}", f'"other", {etag}'):
        unchanged = await get_layout(owner, event, **{"If-None-Match": value})
        assert (unchanged.status_code, unchanged.content) == (304, b"")
        assert unchanged.headers["ETag"] == etag
    changed = await get_layout(owner, event, **{"If-None-Match": '"other"'})
    assert (changed.status_code, changed.json()) == (200, first.json())


async def test_etag_differs_between_events(api, owner):
    """重新建立資料庫後活動編號會重複，因此以內容而不是活動編號判斷。"""
    etags = {
        (await get_layout(owner, await create_published(api, owner))).headers["ETag"]
        for _ in range(2)
    }
    assert len(etags) == 2


async def test_draft_layout_is_never_cached(api, sql, owner):
    """草稿仍可能匯入新的座位，發布後必須看到完整的內容。"""
    event = await create_draft(api, owner, seats=1)

    async def count() -> int:
        response = await get_layout(owner, event)
        return len(response.json()["zones"][0]["rows"][0]["seats"])

    draft = await get_layout(owner, event)
    assert draft.headers["Cache-Control"] == "no-store"
    assert "ETag" not in draft.headers
    assert await count() == 1
    await add_seats(sql, event, "A", [("1", 99)])
    assert await count() == 2
    await add_seats(sql, event, "A", [("1", 100)])
    await owner.client.post(f"/events/{event['id']}/publish", json={"version": event["version"]})
    assert await count() == 3


async def test_only_the_most_recent_layouts_are_kept(api, owner, monkeypatch):
    monkeypatch.setattr("app.modules.realtime.seat_maps.MAX_CACHED_LAYOUTS", 2)
    events = [await create_published(api, owner) for _ in range(3)]
    for event in (events[0], events[1], events[0], events[2]):
        await get_layout(owner, event)
    assert list(api.app.state.seat_maps._layouts) == [events[0]["id"], events[2]["id"]]


async def test_status_lists_every_seat_with_the_last_number(api, sql, database_url, owner):
    event = await create_published(api, owner)
    first, second, third, fourth = await seat_ids(sql, event)
    empty = SeatSnapshot.model_validate((await get_status(owner, event)).json())
    assert (empty.event_id, empty.seq) == (event["id"], 0)
    assert {(seat.status, seat.version) for seat in empty.seats} == {("available", 1)}

    await place_order(owner, event, seats=[first])
    await cancel_order(owner, await place_order(owner, event, seats=[second]))
    async with running_worker(database_url) as worker:
        await run_task(worker, "number_seat_events")
    # 尚未編號的變更也會出現在狀態中，但不計入 seq
    await place_order(owner, event, seats=[third])
    response = await get_status(owner, event)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {
        "event_id": event["id"],
        "seq": 3,
        "seats": [
            {"seat_id": first, "status": "held", "version": 2},
            {"seat_id": second, "status": "available", "version": 3},
            {"seat_id": third, "status": "held", "version": 2},
            {"seat_id": fourth, "status": "available", "version": 1},
        ],
    }


async def test_status_without_seats(api, owner):
    event = await create_draft(api, owner)
    assert (await get_status(owner, event)).json() == {
        "event_id": event["id"],
        "seq": 0,
        "seats": [],
    }


@pytest.mark.parametrize("name", ["layout", "status"])
async def test_content_is_compressed_only_when_accepted(api, owner, name):
    event = await create_published(api, owner)
    path = f"/events/{event['id']}/seats/{name}"
    compressed = await owner.client.get(path)
    plain = await owner.client.get(path, headers={"Accept-Encoding": "identity"})
    assert compressed.headers["Content-Encoding"] == "gzip"
    assert "Content-Encoding" not in plain.headers
    assert compressed.headers["Vary"] == plain.headers["Vary"] == "Accept-Encoding"
    # httpx 會自動解壓縮
    assert compressed.json() == plain.json()


@pytest.mark.parametrize("name", ["layout", "status"])
async def test_draft_is_visible_only_to_the_owner_and_admins(api, owner, name):
    event = await create_draft(api, owner, seats=1)
    path = f"/events/{event['id']}/seats/{name}"
    admin, stranger, viewer = [
        await sign_in(api, role) for role in (Role.ADMIN, Role.USER, Role.VIEWER)
    ]
    for account in (owner, admin):
        assert (await account.client.get(path)).status_code == 200
    for account in (stranger, viewer):
        response = await account.client.get(path)
        assert (response.status_code, error_code(response)) == (404, "not_found")
    await owner.client.post(f"/events/{event['id']}/publish", json={"version": event["version"]})
    for account in (stranger, viewer):
        assert (await account.client.get(path)).status_code == 200


async def test_simultaneous_requests_read_the_seats_once(api, owner, monkeypatch):
    """每次讀取都要處理所有座位。使用者各自的權限仍逐一檢查。"""
    event = await create_published(api, owner)
    seat_maps = api.app.state.seat_maps
    reads = 0
    read = seat_maps._status_reads._read

    async def slow_read(event_id: int):
        nonlocal reads
        reads += 1
        await asyncio.sleep(0.05)
        return await read(event_id)

    monkeypatch.setattr(seat_maps._status_reads, "_read", slow_read)
    responses = await asyncio.gather(*(get_status(owner, event) for _ in range(30)))
    assert {response.status_code for response in responses} == {200}
    assert reads <= 3
