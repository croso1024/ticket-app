"""活動列表：可見性、篩選、排序與分頁（E5、E6、E12、E13）。"""

from datetime import UTC, datetime, timedelta

import pytest

from app.api.pagination import encode_cursor
from app.modules.auth.roles import Role
from tests.support.accounts import Account, log_in, sign_in
from tests.support.api import error_code
from tests.support.events import create_draft, create_published

SORTS = ["created_at", "-created_at", "sale_starts_at", "-sale_starts_at"]


async def get_page(account: Account, **parameters):
    response = await account.client.get("/events", params=parameters)
    assert response.status_code == 200, response.text
    return response.json()


async def listed_ids(account: Account, **parameters) -> list[int]:
    return [event["id"] for event in (await get_page(account, **parameters))["items"]]


async def every_page(account: Account, **parameters) -> list[list[int]]:
    """由第一頁讀到最後一頁，回傳每一頁的活動編號。"""
    pages, cursor = [], {}
    while True:
        page = await get_page(account, **parameters, **cursor)
        pages.append([event["id"] for event in page["items"]])
        # 接續的位置錯誤時可能一直讀到相同的內容，必須失敗而不是永遠執行
        assert len(pages) <= 50, "翻頁沒有結束"
        if page["next_cursor"] is None:
            return pages
        cursor = {"cursor": page["next_cursor"]}


def invalid_field(response) -> str:
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    [problem] = response.json()["error"]["details"]["fields"]
    # 使用者會看到的訊息一律為中文
    assert not problem["message"].isascii()
    return problem["field"]


@pytest.fixture
async def owner(api):
    return await sign_in(api)


async def add_events(sql, owner: Account, count: int, **columns: str) -> list[int]:
    """直接寫入已發布的活動，`columns` 為各欄位的 SQL，可使用 `n`（由 1 開始）。"""
    values = {
        "title": "'活動 ' || n",
        "status": "'published'",
        "created_at": "now() - n * interval '1 minute'",
        "sale_starts_at": "now() + n * interval '1 hour'",
    } | columns
    rows = await sql.fetch(
        f"""
        INSERT INTO events (created_by, description, category, venue, sale_ends_at,
                            {", ".join(values)})
        SELECT $1, '', '演唱會', '範例體育館', now() + interval '1 year',
               {", ".join(values.values())}
        FROM generate_series(1, $2::int) AS n
        RETURNING id
        """,
        owner.user.id,
        count,
    )
    await sql.execute(
        "INSERT INTO event_zones (event_id, zone_code, price)"
        " SELECT id, 'A', 100 FROM events WHERE id = ANY($1::bigint[])",
        [row["id"] for row in rows],
    )
    return [row["id"] for row in rows]


# 內容與可見性


async def test_items_are_the_same_as_the_single_event(api, owner):
    """U13：與單一活動的格式相同，server_time 位於最外層。"""
    events = [await create_draft(api, owner), await create_published(api, owner)]
    page = await get_page(owner)
    assert set(page) == {"items", "next_cursor", "server_time"}
    assert page["next_cursor"] is None
    assert page["server_time"].endswith("Z")
    expected = []
    for event in reversed(events):
        single = (await owner.client.get(f"/events/{event['id']}")).json()
        assert single.pop("server_time")
        expected.append(single)
    assert page["items"] == expected


async def test_empty_list_still_has_the_server_time(api, owner):
    page = await get_page(owner)
    assert (page["items"], page["next_cursor"]) == ([], None)
    assert abs(datetime.fromisoformat(page["server_time"]) - datetime.now(UTC)) < timedelta(
        minutes=1
    )


async def test_list_shows_exactly_what_each_user_can_open(api, owner):
    """列表與單一活動各自判斷可見性，兩者必須一致。"""
    other, admin = await sign_in(api), await sign_in(api, Role.ADMIN)
    viewer = await sign_in(api, Role.VIEWER)
    draft, published = await create_draft(api, owner), await create_published(api, owner)
    others_draft = await create_draft(api, other)
    everything = [draft["id"], published["id"], others_draft["id"]]
    expected = {
        owner: [draft["id"], published["id"]],
        other: [published["id"], others_draft["id"]],
        admin: everything,
        viewer: [published["id"]],
    }
    for account, ids in expected.items():
        assert await listed_ids(account, sort="created_at") == ids
        can_open = [
            event_id
            for event_id in everything
            if (await account.client.get(f"/events/{event_id}")).status_code == 200
        ]
        assert can_open == ids


async def test_creator_changed_to_viewer_no_longer_sees_drafts(api, sql, owner):
    await create_draft(api, owner)
    published = await create_published(api, owner)
    await sql.execute("UPDATE users SET role = 'viewer' WHERE id = $1", owner.user.id)
    viewer = Account(owner.user, await log_in(api, owner.user))
    assert await listed_ids(viewer) == [published["id"]]
    assert await listed_ids(viewer, mine=True) == [published["id"]]
    assert await listed_ids(viewer, status="draft") == []


async def test_filters_do_not_reveal_drafts_of_others(api, owner):
    other = await sign_in(api)
    await create_draft(api, owner, title="尚未公開")
    assert await listed_ids(other, status="draft") == []
    assert await listed_ids(other, q="尚未公開") == []


# 篩選


async def test_filter_by_status_and_owner(api, owner):
    admin = await sign_in(api, Role.ADMIN)
    draft, published = await create_draft(api, owner), await create_published(api, owner)
    own = await create_draft(api, admin)
    assert await listed_ids(admin, status="draft") == [own["id"], draft["id"]]
    assert await listed_ids(admin, status="published") == [published["id"]]
    assert await listed_ids(admin, mine=True) == [own["id"]]
    assert await listed_ids(admin, mine=False) == await listed_ids(admin)
    assert await listed_ids(admin, mine=True, status="published") == []


async def test_category_must_be_identical(api, owner):
    concert = await create_draft(api, owner, category="演唱會")
    await create_draft(api, owner, category="演唱會周邊")
    assert await listed_ids(owner, category="演唱會") == [concert["id"]]
    # 前後的空白與建立活動時相同，一律移除
    assert await listed_ids(owner, category=" 演唱會 ") == [concert["id"]]
    assert await listed_ids(owner, category="演唱") == []


@pytest.mark.parametrize(
    ("keyword", "expected"),
    [
        ("星光", ["冬日星光 Live"]),
        ("live", ["冬日星光 Live", "LIVE 100%"]),
        (" LIVE ", ["冬日星光 Live", "LIVE 100%"]),
        # 不是萬用字元
        ("%", ["LIVE 100%"]),
        ("_", ["a_b"]),
        ("a\\", []),
        ("星 光", []),
        # 只搜尋標題
        ("範例體育館", []),
    ],
)
async def test_title_keyword(api, owner, keyword, expected):
    for title in ("冬日星光 Live", "LIVE 100%", "a_b"):
        await create_draft(api, owner, title=title)
    page = await get_page(owner, q=keyword, sort="created_at")
    assert [event["title"] for event in page["items"]] == expected


async def test_sale_start_range_includes_both_ends(api, owner):
    starts = [f"2026-12-{day}T04:00:00Z" for day in (24, 25, 26)]
    events = [
        await create_draft(api, owner, sale_starts_at=time, sale_ends_at="2027-01-01T00:00:00Z")
        for time in starts
    ]
    ids = [event["id"] for event in events]

    async def between(**limits):
        return await listed_ids(owner, sort="sale_starts_at", **limits)

    assert await between(sale_starts_from=starts[1]) == ids[1:]
    assert await between(sale_starts_to=starts[1]) == ids[:2]
    assert await between(sale_starts_from=starts[1], sale_starts_to=starts[1]) == [ids[1]]
    # 其他時區表示的相同時間
    assert await between(sale_starts_from="2026-12-25T12:00:00.000001+08:00") == [ids[2]]


@pytest.mark.parametrize(
    ("parameters", "field"),
    [
        ({"status": "ended"}, "status"),
        ({"sort": "title"}, "sort"),
        # 提前結束售票會改變其值，因此不提供
        ({"sort": "sale_ends_at"}, "sort"),
        ({"mine": "maybe"}, "mine"),
        ({"q": " "}, "q"),
        ({"q": "a" * 201}, "q"),
        ({"q": "a\x00"}, "q"),
        ({"category": ""}, "category"),
        ({"category": "a" * 51}, "category"),
        ({"sale_starts_from": "2026-12-24"}, "sale_starts_from"),
        ({"sale_starts_to": "2026-12-24T04:00:00"}, "sale_starts_to"),
        ({"limit": "0"}, "limit"),
        ({"limit": "101"}, "limit"),
    ],
)
async def test_invalid_parameters(owner, parameters, field):
    assert invalid_field(await owner.client.get("/events", params=parameters)) == field


# 排序與分頁


async def test_default_order_is_newest_first(api, sql, owner):
    ids = await add_events(sql, owner, 25)
    page = await get_page(owner)
    assert [event["id"] for event in page["items"]] == ids[:20]
    assert page["next_cursor"]


@pytest.mark.parametrize("sort", SORTS)
@pytest.mark.parametrize("limit", [1, 4, 5, 100])
async def test_pages_cover_every_event_once_in_order(sql, owner, sort, limit):
    """排序值相同時依編號，因此分頁剛好落在相同的值之間也不會重複或遺漏。"""
    ids = await add_events(
        sql,
        owner,
        20,
        created_at="now() - (n / 7) * interval '1 minute'",
        sale_starts_at="now() + (n / 7) * interval '1 microsecond'",
    )
    pages = await every_page(owner, sort=sort, limit=limit)
    # created_at 由大到小寫入，sale_starts_at 則由小到大
    groups = [[event_id for n, event_id in enumerate(ids, 1) if n // 7 == g] for g in range(3)]
    if sort in ("created_at", "-created_at"):
        groups.reverse()
    ascending = [event_id for group in groups for event_id in group]
    expected = ascending[::-1] if sort.startswith("-") else ascending
    assert [event_id for page in pages for event_id in page] == expected
    # 筆數剛好為每頁筆數的倍數時，不會多出空的一頁
    assert [len(page) for page in pages] == [limit] * (20 // limit) + (
        [20 % limit] if 20 % limit else []
    )


async def test_page_continues_after_its_last_event_is_deleted(sql, owner):
    """以排序值接續，不需要該筆活動仍然存在。"""
    ids = await add_events(sql, owner, 6)
    first = await get_page(owner, limit=3)
    await sql.execute("DELETE FROM events WHERE id = ANY($1::bigint[])", ids[:3])
    assert await listed_ids(owner, limit=3, cursor=first["next_cursor"]) == ids[3:]


async def test_ending_a_sale_between_pages_changes_nothing(api, sql, owner):
    admin = await sign_in(api, Role.ADMIN)
    ids = await add_events(sql, owner, 6)
    first = await get_page(owner, sort="sale_starts_at", limit=3)
    for event_id in (ids[0], ids[5]):
        response = await admin.client.post(f"/admin/events/{event_id}/end-sale")
        assert response.status_code == 200
    second = await listed_ids(owner, sort="sale_starts_at", limit=3, cursor=first["next_cursor"])
    assert second == ids[3:]


@pytest.mark.parametrize(
    "changes",
    [
        {"sort": "created_at"},
        {"status": "published"},
        {"category": "演唱會"},
        {"q": "活動"},
        {"mine": True},
        {"sale_starts_from": "2026-01-01T00:00:00Z"},
        {"sale_starts_to": "2099-01-01T00:00:00Z"},
    ],
)
async def test_cursor_belongs_to_the_same_filters(sql, owner, changes):
    await add_events(sql, owner, 3)
    cursor = (await get_page(owner, limit=1))["next_cursor"]
    response = await owner.client.get("/events", params={"cursor": cursor, **changes})
    assert invalid_field(response) == "cursor"


async def test_page_size_may_change_between_pages(sql, owner):
    ids = await add_events(sql, owner, 5)
    cursor = (await get_page(owner, limit=1))["next_cursor"]
    assert await listed_ids(owner, limit=10, cursor=cursor) == ids[1:]


@pytest.mark.parametrize(
    "position",
    [
        [],
        [1],
        ["2026-12-24T04:00:00Z"],
        ["2026-12-24T04:00:00", 1],
        ["0001-01-01T00:00:00+08:00", 1],
        ["2026-12-24T04:00:00Z", 0],
        ["2026-12-24T04:00:00Z", 2**63],
        ["2026-12-24T04:00:00Z", None],
        [None, 1],
        ["2026-12-24T04:00:00Z", 1, 1],
    ],
)
async def test_forged_cursor_is_not_a_server_error(owner, position):
    filters = dict.fromkeys(
        (
            "status",
            "category",
            "title_keyword",
            "created_by",
            "sale_starts_from",
            "sale_starts_to",
        )
    ) | {"sort": "-created_at"}
    valid = encode_cursor(["2026-12-24T04:00:00Z", 1], filters)
    assert await listed_ids(owner, cursor=valid) == []
    response = await owner.client.get(
        "/events", params={"cursor": encode_cursor(position, filters)}
    )
    assert invalid_field(response) == "cursor"
