"""建立測試用的活動與座位。"""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.tools.seats import generate_seats
from tests.support.accounts import Account
from tests.support.api import RunningApi


def event_request(**overrides: Any) -> dict[str, Any]:
    """合法的建立活動內容，售票期間為一小時前到一天後。"""
    now = datetime.now(UTC)
    return {
        "title": "冬日星光演唱會",
        "description": "第一行\n第二行",
        "category": "演唱會",
        "venue": "範例體育館",
        "sale_starts_at": (now - timedelta(hours=1)).isoformat(),
        "sale_ends_at": (now + timedelta(days=1)).isoformat(),
        "zones": [{"zone_code": "A", "price": 4800}, {"zone_code": "B", "price": 3600}],
    } | overrides


async def create_draft(
    api: RunningApi, owner: Account, *, seats: int = 0, **overrides: Any
) -> dict[str, Any]:
    """建立草稿，並在第一個區域產生一排 `seats` 個座位。回傳活動內容。"""
    response = await owner.client.post("/events", json=event_request(**overrides))
    assert response.status_code == 201, response.text
    event = response.json()
    if seats:
        async with api.runtime.db.transaction() as connection:
            await generate_seats(
                connection,
                event_id=event["id"],
                zone_code=event["zones"][0]["zone_code"],
                rows=1,
                seats_per_row=seats,
            )
    return event


async def create_published(
    api: RunningApi, owner: Account, *, seats: int = 4, **overrides: Any
) -> dict[str, Any]:
    event = await create_draft(api, owner, seats=seats, **overrides)
    response = await owner.client.post(
        f"/events/{event['id']}/publish", json={"version": event["version"]}
    )
    assert response.status_code == 200, response.text
    return response.json()
