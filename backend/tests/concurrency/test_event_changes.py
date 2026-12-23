"""修改、停售、刪除與其他操作同時發生，以及持續寫入時翻頁。"""

import asyncio
import itertools
import random
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from app.core.checkpoints import Checkpoint, pause_at
from app.modules.auth.roles import Role
from app.modules.seat_import.jobs import TASK_NAME
from app.tools.seats import generate_seats
from tests.support.accounts import log_in, sign_in
from tests.support.api import make_settings, running_api, warm_up
from tests.support.database import wait_until_blocked
from tests.support.events import create_draft, create_published
from tests.support.imports import create_import, csv_file, request_import, seat_rows
from tests.support.orders import outcome, place_order, request_order, sign_in_many
from tests.support.worker import run_task, running_worker

pytestmark = pytest.mark.usefixtures("consistent_data")

# 不應等待鎖的操作，超過此時間即視為被擋住
NOT_BLOCKED_SECONDS = 5


@pytest.fixture
async def replicas(database_url):
    """兩個 API 副本，各自擁有連線池。"""
    settings = make_settings(database_url)
    async with running_api(settings) as first, running_api(settings) as second:
        yield first, second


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


async def patch(account, event, **changes):
    body = {"version": event["version"]} | changes
    return await account.client.patch(f"/events/{event['id']}", json=body)


async def publish(account, event):
    return await account.client.post(
        f"/events/{event['id']}/publish", json={"version": event["version"]}
    )


async def end_sale(account, event):
    return await account.client.post(f"/admin/events/{event['id']}/end-sale")


async def delete(account, event):
    return await account.client.delete(f"/events/{event['id']}")


# 修改


async def test_only_one_of_simultaneous_edits_succeeds(replicas, sql):
    """兩個副本上的多個編輯者都以相同的 version 儲存，只有一人成功，其餘得知衝突。"""
    first, second = replicas
    owner = await sign_in(first)
    clients = [owner.client, await log_in(second, owner.user)]
    draft = await create_draft(first, owner)
    await warm_up(*replicas)
    responses = await asyncio.gather(
        *(
            clients[n % 2].patch(
                f"/events/{draft['id']}",
                json={"version": 1, "title": f"標題 {n}", "venue": f"場地 {n}"},
            )
            for n in range(12)
        )
    )
    assert Counter(map(outcome, responses)) == {"200": 1, "version_conflict": 11}
    [saved] = [response.json() for response in responses if response.status_code == 200]
    row = await sql.fetchrow("SELECT title, venue, version FROM events")
    assert tuple(row) == (saved["title"], saved["venue"], 2)


async def test_edit_waiting_for_another_edit_sees_the_new_version(sql, api, owner):
    """固定先後順序：version 必須在取得鎖之後才讀取。"""
    draft = await create_draft(api, owner)
    with pause_at(Checkpoint.EVENT_UPDATE_LOCKED) as gate:
        first = asyncio.create_task(patch(owner, draft, title="先取得鎖"))
        await gate.reached()
        second = asyncio.create_task(patch(owner, draft, title="後取得鎖"))
        await wait_until_blocked(sql)
        gate.release()
        responses = await asyncio.gather(first, second)
    assert [outcome(response) for response in responses] == ["200", "version_conflict"]
    assert responses[1].json()["error"]["details"] == {"current_version": 2}
    assert await sql.fetchval("SELECT title FROM events") == "先取得鎖"


async def test_publishing_while_the_event_is_being_edited(sql, api, owner):
    """發布的人看到的是修改前的內容，因此必須拒絕，不可發布沒有看過的價格。"""
    draft = await create_draft(api, owner, seats=1)
    with pause_at(Checkpoint.EVENT_UPDATE_LOCKED) as gate:
        editing = asyncio.create_task(patch(owner, draft, zones=[{"zone_code": "A", "price": 1}]))
        await gate.reached()
        publishing = asyncio.create_task(publish(owner, draft))
        await wait_until_blocked(sql)
        gate.release()
        assert outcome(await editing) == "200"
    assert outcome(await publishing) == "version_conflict"
    assert await sql.fetchval("SELECT status FROM events") == "draft"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"zones": [{"zone_code": "A", "price": 1}]}, "event_already_published"),
        ({"sale_ends_at": "2031-01-01T00:00:00Z"}, "event_already_published"),
        ({"title": "新的標題"}, "version_conflict"),
    ],
)
async def test_editing_while_the_event_is_being_published(sql, api, owner, changes, expected):
    """等待發布完成後，必須以發布後的狀態判斷，否則發布後價格仍會改變（E1）。"""
    draft = await create_draft(api, owner, seats=1)
    with pause_at(Checkpoint.EVENT_PUBLISH_LOCKED) as gate:
        publishing = asyncio.create_task(publish(owner, draft))
        await gate.reached()
        editing = asyncio.create_task(patch(owner, draft, **changes))
        await wait_until_blocked(sql)
        gate.release()
        published = (await publishing).json()
    assert outcome(await editing) == expected
    current = (await owner.client.get(f"/events/{draft['id']}")).json()
    assert current | {"server_time": None} == published | {"server_time": None}


async def test_zone_is_not_removed_while_seats_are_being_added(sql, api, owner):
    """座位會隨區域一起刪除，因此必須等待新增座位的一方提交後才檢查。"""
    draft = await create_draft(api, owner)
    async with api.runtime.db.transaction() as connection:
        await generate_seats(
            connection, event_id=draft["id"], zone_code="A", rows=1, seats_per_row=2
        )
        editing = asyncio.create_task(patch(owner, draft, zones=[{"zone_code": "B", "price": 1}]))
        await wait_until_blocked(sql)
    assert outcome(await editing) == "zone_has_seats"
    assert await sql.fetchval("SELECT count(*) FROM seats") == 2


async def test_zones_do_not_change_while_a_file_is_being_accepted(sql, api, owner):
    """I2：匯入以建立 job 時的區域檢查檔案。"""
    draft = await create_draft(api, owner)
    with pause_at(Checkpoint.IMPORT_CREATE_LOCKED) as gate:
        uploading = asyncio.create_task(request_import(owner, draft, csv_file("A,R1,1")))
        await gate.reached()
        editing = asyncio.create_task(patch(owner, draft, zones=[{"zone_code": "B", "price": 1}]))
        await wait_until_blocked(sql)
        gate.release()
        assert outcome(await uploading) == "202"
    assert outcome(await editing) == "import_in_progress"


async def test_editing_does_not_block_orders(api, owner):
    event = await create_published(api, owner)
    buyer = await sign_in(api)
    with pause_at(Checkpoint.EVENT_UPDATE_LOCKED) as gate:
        editing = asyncio.create_task(patch(owner, event, title="新的標題"))
        await gate.reached()
        async with asyncio.timeout(NOT_BLOCKED_SECONDS):
            await place_order(buyer, event)
        gate.release()
        assert outcome(await editing) == "200"


# 提前結束售票


async def test_simultaneous_requests_end_the_sale_once(api, sql, owner, admin):
    event = await create_published(api, owner)
    await warm_up(api)
    responses = await asyncio.gather(*(end_sale(admin, event) for _ in range(10)))
    assert Counter(map(outcome, responses)) == {"200": 10}
    results = {(r.json()["version"], r.json()["sale_ends_at"]) for r in responses}
    assert len(results) == 1
    assert await sql.fetchval("SELECT version FROM events") == event["version"] + 1


async def test_ending_the_sale_does_not_wait_for_orders(api, owner, admin):
    """B30：下單已通過檢查時照常完成，停售不需等待；之後的下單一律拒絕。

    熱賣時隨時都有進行中的下單，停售若必須等待就可能一直無法生效。
    """
    event = await create_published(api, owner)
    buyer = await sign_in(api)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        ordering = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        async with asyncio.timeout(NOT_BLOCKED_SECONDS):
            assert outcome(await end_sale(admin, event)) == "200"
        late = await request_order(owner, event)
        gate.release()
        assert outcome(await ordering) == "201"
    assert outcome(late) == "sale_not_open"
    assert late.json()["error"]["details"] == {"reason": "ended"}


async def test_no_order_is_accepted_after_the_sale_ended(replicas, sql):
    """兩個副本持續下單的途中停售：回應之後才送出的下單全部被拒絕，也沒有系統錯誤。"""
    first, _ = replicas
    admin = await sign_in(first, Role.ADMIN)
    event = await create_published(first, admin, seats=200)
    buyers = await sign_in_many(20, *replicas)
    await warm_up(*replicas)
    ended = asyncio.Event()
    before, after = Counter(), Counter()

    async def keep_ordering(buyer):
        rejected = 0
        while rejected < 3:
            results = after if ended.is_set() else before
            result = outcome(await request_order(buyer, event))
            results[result] += 1
            rejected += result == "sale_not_open"

    ordering = [asyncio.create_task(keep_ordering(buyer)) for buyer in buyers]
    async with asyncio.timeout(30):
        while before["201"] < 10:  # noqa: ASYNC110 - 等到確實有人買到票
            await asyncio.sleep(0.001)
        assert outcome(await end_sale(admin, event)) == "200"
        ended.set()
        await asyncio.gather(*ordering)
    assert before.keys() <= {"201", "purchase_limit_exceeded", "sale_not_open"}
    assert after.keys() == {"sale_not_open"}
    assert await sql.fetchval("SELECT count(*) FROM orders") == before["201"]


# 刪除


async def test_deleting_waits_for_an_order_in_progress(sql, api, owner):
    """下單已通過檢查但尚未提交時，刪除必須等待，之後得知已有訂單。"""
    event = await create_published(api, owner)
    buyer = await sign_in(api)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        ordering = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        deleting = asyncio.create_task(delete(owner, event))
        await wait_until_blocked(sql)
        gate.release()
        assert outcome(await ordering) == "201"
    assert outcome(await deleting) == "event_has_orders"
    assert await sql.fetchval("SELECT count(*) FROM events") == 1


async def test_deleting_an_event_on_sale_does_not_wait(api, owner):
    """已有訂單時立即拒絕。若先等待鎖，熱賣時會一直等不到。"""
    event = await create_published(api, owner)
    buyer = await sign_in(api)
    await place_order(buyer, event)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        ordering = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        async with asyncio.timeout(NOT_BLOCKED_SECONDS):
            assert outcome(await delete(owner, event)) == "event_has_orders"
        gate.release()
        assert outcome(await ordering) == "201"


async def test_waiting_deletion_does_not_block_others(sql, api, owner, admin):
    """開賣瞬間刪除時會等待進行中的下單。等待期間不可擋住其他下單、修改，尤其是停售。"""
    event = await create_published(api, owner)
    buyer = await sign_in(api)
    with pause_at(Checkpoint.ORDER_SEATS_LOCKED) as gate:
        ordering = asyncio.create_task(request_order(buyer, event))
        await gate.reached()
        deleting = asyncio.create_task(delete(owner, event))
        await wait_until_blocked(sql)
        async with asyncio.timeout(NOT_BLOCKED_SECONDS):
            await place_order(admin, event)
            assert outcome(await patch(owner, event, title="新的標題")) == "200"
            assert outcome(await end_sale(admin, event)) == "200"
        assert not deleting.done()
        gate.release()
        assert outcome(await ordering) == "201"
    assert outcome(await deleting) == "event_has_orders"


@pytest.mark.parametrize(
    "operation",
    ["order", "edit", "publish", "end_sale", "import", "delete"],
)
async def test_operation_waiting_for_the_deletion_reports_not_found(
    sql, api, owner, admin, operation
):
    event = await create_published(api, owner)
    with pause_at(Checkpoint.EVENT_DELETE_LOCKED) as gate:
        deleting = asyncio.create_task(delete(owner, event))
        await gate.reached()
        request = {
            "order": lambda: request_order(admin, event),
            "edit": lambda: patch(owner, event, title="新的標題"),
            "publish": lambda: publish(owner, event),
            "end_sale": lambda: end_sale(admin, event),
            "import": lambda: request_import(owner, event, csv_file("A,R1,1")),
            "delete": lambda: delete(admin, event),
        }[operation]
        waiting = asyncio.create_task(request())
        await wait_until_blocked(sql)
        gate.release()
        assert outcome(await deleting) == "204"
    assert outcome(await waiting) == "not_found"
    for table in ("events", "seats", "orders", "import_jobs"):
        assert await sql.fetchval(f"SELECT count(*) FROM {table}") == 0


async def test_deletion_and_orders_at_the_same_time(replicas, sql):
    """不固定先後順序，重複多次。活動已刪除就沒有任何訂單，有訂單就沒有刪除，且不可 deadlock。"""
    first, _ = replicas
    owner = await sign_in(first)
    buyers = await sign_in_many(8, *replicas)
    await warm_up(*replicas)
    results = Counter()
    for delay in range(12):
        event = await create_published(first, owner, seats=20)

        async def delete_later(event=event, delay=delay):
            # 逐次延後，讓刪除分別落在下單的不同階段
            await asyncio.sleep(delay * 0.002)
            return await delete(owner, event)

        async with asyncio.timeout(20):
            deletion, *orders = await asyncio.gather(
                delete_later(), *(request_order(buyer, event) for buyer in buyers)
            )
        outcomes = Counter(map(outcome, orders))
        created = await sql.fetchval("SELECT count(*) FROM orders WHERE event_id = $1", event["id"])
        remaining = await sql.fetchval("SELECT count(*) FROM events WHERE id = $1", event["id"])
        result = outcome(deletion)
        results[result] += 1
        if result == "204":
            assert (remaining, created, outcomes) == (0, 0, {"not_found": 8})
        else:
            assert (result, remaining, outcomes) == ("event_has_orders", 1, {"201": 8})
            assert created == 8
    # 至少有一次在下單的途中刪除，否則沒有測到同時發生的情況
    assert results["event_has_orders"]


async def test_deleting_while_a_file_is_being_accepted(sql, api, owner):
    draft = await create_draft(api, owner)
    with pause_at(Checkpoint.IMPORT_CREATE_LOCKED) as gate:
        uploading = asyncio.create_task(request_import(owner, draft, csv_file("A,R1,1")))
        await gate.reached()
        deleting = asyncio.create_task(delete(owner, draft))
        await wait_until_blocked(sql)
        gate.release()
        assert outcome(await uploading) == "202"
    assert outcome(await deleting) == "import_in_progress"
    assert await sql.fetchval("SELECT count(*) FROM import_jobs") == 1


async def test_deleting_before_and_during_writing(sql, api, owner, worker):
    """I2：已領取時拒絕刪除。寫入途中則等待，匯入完成後連同所有座位一起刪除，不可 deadlock。"""
    draft = await create_draft(api, owner)
    await create_import(owner, draft, csv_file(*seat_rows(12_000)))
    with pause_at(Checkpoint.IMPORT_RUN_LOCKED) as claimed:
        running = asyncio.create_task(run_task(worker, TASK_NAME))
        await claimed.reached()
        assert outcome(await delete(owner, draft)) == "import_in_progress"
        with pause_at(Checkpoint.IMPORT_BATCH_WRITTEN) as writing:
            claimed.release()
            await writing.reached()
            deleting = asyncio.create_task(delete(owner, draft))
            await wait_until_blocked(sql)
            writing.release()
            async with asyncio.timeout(20):
                assert await running
                assert outcome(await deleting) == "204"
    for table in ("events", "seats", "import_jobs"):
        assert await sql.fetchval(f"SELECT count(*) FROM {table}") == 0


# 分頁


@pytest.mark.parametrize("sort", ["created_at", "-created_at", "sale_starts_at", "-sale_starts_at"])
async def test_pages_under_continuous_writes(replicas, sort):
    """翻頁期間持續新增與刪除其他活動，原有的活動必須剛好各出現一次。"""
    first, second = replicas
    admin = await sign_in(first, Role.ADMIN)
    reader = await log_in(second, admin.user)
    base = datetime.now(UTC).replace(microsecond=0)
    minutes = random.Random(0)

    async def create() -> int:
        # 只有 20 種開賣時間，因此新的活動會落在已讀過、正在讀取與尚未讀取的各頁，也常與原有的相同
        starts_at = base + timedelta(minutes=minutes.randrange(20))
        event = await create_draft(first, admin, sale_starts_at=starts_at.isoformat())
        return event["id"]

    existing = {await create() for _ in range(60)}
    await warm_up(*replicas)
    written = itertools.count(1)
    latest = 0
    has_finished = asyncio.Event()

    async def keep_writing() -> None:
        nonlocal latest
        while not has_finished.is_set():
            event_ids = [await create() for _ in range(3)]
            assert outcome(await delete(admin, {"id": event_ids[0]})) == "204"
            latest = next(written)

    writers = [asyncio.create_task(keep_writing()) for _ in range(4)]
    seen: list[int] = []
    keys: list[tuple[datetime, int]] = []
    cursor: dict[str, str] = {}
    try:
        async with asyncio.timeout(60):
            # 依建立時間由舊到新時，新的活動一直排在最後，因此讀完原有的活動就停止
            while not existing <= set(seen):
                response = await reader.get("/events", params={"sort": sort, "limit": 7} | cursor)
                page = response.json()
                seen += [event["id"] for event in page["items"]]
                keys += [
                    (datetime.fromisoformat(event[sort.removeprefix("-")]), event["id"])
                    for event in page["items"]
                ]
                if page["next_cursor"] is None:
                    break
                cursor = {"cursor": page["next_cursor"]}
                # 確認兩頁之間真的有寫入
                target = latest + 2
                while latest < target:  # noqa: ASYNC110 - 等待其他 task 的進度
                    await asyncio.sleep(0.001)
    finally:
        has_finished.set()
        await asyncio.gather(*writers)
    assert existing <= set(seen), "有遺漏的活動"
    assert len(seen) == len(set(seen)), "有重複的活動"
    assert keys == sorted(keys, reverse=sort.startswith("-"))
