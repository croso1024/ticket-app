"""持續寫入時翻頁。"""

import asyncio
import itertools
import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.modules.auth.roles import Role
from tests.support.accounts import log_in, sign_in
from tests.support.api import make_settings, running_api, warm_up
from tests.support.events import create_draft

pytestmark = pytest.mark.usefixtures("consistent_data")


@pytest.fixture
async def replicas(database_url):
    """兩個 API 副本，各自擁有連線池。"""
    settings = make_settings(database_url)
    async with running_api(settings) as first, running_api(settings) as second:
        yield first, second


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
            async with first.runtime.db.transaction() as connection:
                await connection.execute(
                    text("DELETE FROM events WHERE id = :id"), {"id": event_ids[0]}
                )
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
