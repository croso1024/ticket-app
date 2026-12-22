"""以腳本產生座位。"""

import json
import os
import subprocess
import sys

import pytest

from app.tools.seats import SeatGenerationError, generate_seats
from tests.support.accounts import create_user, sign_in
from tests.support.events import create_draft, create_published
from tests.support.processes import BACKEND_ROOT


def run_tool(database_url: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app.tools.seats", *arguments],
        cwd=BACKEND_ROOT,
        env=os.environ | {"DATABASE_URL": database_url},
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )


async def test_scenario_a(api, sql, database_url):
    owner = await create_user(api, email="user@example.com")
    result = run_tool(database_url, "scenario-a")
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["seats"] == 10_000

    event = await sql.fetchrow("SELECT * FROM events WHERE id = $1", output["event_id"])
    assert (event["status"], event["created_by"]) == ("published", owner.id)
    zones = await sql.fetch(
        """
        SELECT zone_code, count(*) AS seats, count(DISTINCT row_label) AS rows
        FROM seats JOIN event_zones ON event_zones.id = seats.zone_id
        WHERE seats.event_id = $1 AND status = 'available' AND order_id IS NULL
        GROUP BY zone_code ORDER BY zone_code
        """,
        output["event_id"],
    )
    assert [tuple(zone) for zone in zones] == [(code, 2500, 50) for code in "ABCD"]


async def test_scenario_a_requires_the_test_accounts(database_url):
    result = run_tool(database_url, "scenario-a")
    assert result.returncode == 1
    assert "python -m app.setup" in result.stderr


async def test_generate_for_an_existing_draft(api, sql, database_url):
    draft = await create_draft(api, await sign_in(api))
    arguments = ["generate", "--event-id", str(draft["id"]), "--rows", "3", "--seats-per-row", "5"]
    result = run_tool(database_url, *arguments, "--zone", "B")
    assert json.loads(result.stdout) == {"event_id": draft["id"], "seats": 15}
    assert await sql.fetchval("SELECT count(*) FROM seats") == 15

    result = run_tool(database_url, *arguments, "--zone", "Z")
    assert (result.returncode, result.stdout) == (1, "")
    assert "沒有區域 Z" in result.stderr


async def generate(api, event, zone_code="A", rows=1, seats_per_row=2) -> int:
    async with api.runtime.db.transaction() as connection:
        return await generate_seats(
            connection,
            event_id=event["id"],
            zone_code=zone_code,
            rows=rows,
            seats_per_row=seats_per_row,
        )


async def test_seats_cannot_be_added_after_publishing(api, sql):
    event = await create_published(api, await sign_in(api), seats=1)
    with pytest.raises(SeatGenerationError, match="已發布"):
        await generate(api, event, zone_code="B")
    assert await sql.fetchval("SELECT count(*) FROM seats") == 1


async def test_existing_positions_are_rejected_as_a_whole(api, sql):
    draft = await create_draft(api, await sign_in(api), seats=1)
    with pytest.raises(SeatGenerationError, match="已有相同位置"):
        await generate(api, draft, rows=2)
    assert await sql.fetchval("SELECT count(*) FROM seats") == 1
    # 不同區域可以有相同的排與號
    assert await generate(api, draft, zone_code="B") == 2
