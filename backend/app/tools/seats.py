"""以腳本產生座位，供開發與壓測使用。正式的座位由匯入功能建立（docs/PLAN.md 第 6 項）。

    # 為既有的草稿產生 50 排、每排 50 個座位
    docker compose exec api python -m app.tools.seats generate \
        --event-id 12 --zone A --rows 50 --seats-per-row 50

    # 建立並發布情境 A 的活動：4 個區域，共 10,000 個座位，立即開賣
    docker compose exec api python -m app.tools.seats scenario-a

結果以一行 JSON 輸出，方便其他腳本取得活動編號。
"""

import argparse
import asyncio
import json
import sys
from datetime import timedelta

from sqlalchemy import exc, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import Settings
from app.core.database import Database
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.events.models import CreateEventRequest
from app.modules.events.service import create_event, lock_event, publish_event
from app.setup.seed_accounts import TEST_ACCOUNT_EMAILS

SCENARIO_A_ZONES = {"A": 4800, "B": 3600, "C": 2400, "D": 1200}
SCENARIO_A_ROWS = 50
SCENARIO_A_SEATS_PER_ROW = 50


class SeatGenerationError(Exception):
    pass


async def generate_seats(
    connection: AsyncConnection, *, event_id: int, zone_code: str, rows: int, seats_per_row: int
) -> int:
    """在草稿的一個區域產生座位，排的名稱為 1～rows。回傳新增的座位數。"""
    # 與發布使用同一把鎖，避免發布後又新增座位
    await lock_event(connection, event_id)
    result = await connection.execute(
        text("""
            SELECT events.status, event_zones.id AS zone_id
            FROM events
            LEFT JOIN event_zones
                ON event_zones.event_id = events.id AND event_zones.zone_code = :zone_code
            WHERE events.id = :event_id
        """),
        {"event_id": event_id, "zone_code": zone_code},
    )
    event = result.one_or_none()
    if event is None:
        raise SeatGenerationError(f"活動 {event_id} 不存在")
    if event.status != "draft":
        raise SeatGenerationError(f"活動 {event_id} 已發布，不可再新增座位")
    if event.zone_id is None:
        raise SeatGenerationError(f"活動 {event_id} 沒有區域 {zone_code}")
    try:
        inserted = await connection.execute(
            text("""
                INSERT INTO seats (event_id, zone_id, row_label, seat_number)
                SELECT :event_id, :zone_id, CAST(row_number AS text), seat_number
                FROM generate_series(1, :rows) AS row_number,
                     generate_series(1, :seats_per_row) AS seat_number
                ORDER BY row_number, seat_number
            """),
            {
                "event_id": event_id,
                "zone_id": event.zone_id,
                "rows": rows,
                "seats_per_row": seats_per_row,
            },
        )
    except exc.IntegrityError as error:
        raise SeatGenerationError(f"區域 {zone_code} 已有相同位置的座位") from error
    return inserted.rowcount


async def create_scenario_a(db: Database, *, single_zone: bool = False) -> dict[str, int]:
    """建立並發布 10,000 個座位的活動。`single_zone` 時全部位於同一區，所有人競爭相同的座位。"""
    zones = dict(list(SCENARIO_A_ZONES.items())[:1]) if single_zone else SCENARIO_A_ZONES
    rows = SCENARIO_A_ROWS * len(SCENARIO_A_ZONES) // len(zones)
    async with db.transaction() as connection:
        result = await connection.execute(
            text("SELECT id, email, now() AS now FROM users WHERE email = :email"),
            {"email": TEST_ACCOUNT_EMAILS[Role.USER]},
        )
        owner = result.one_or_none()
    if owner is None:
        raise SeatGenerationError("找不到測試帳號，請先執行 python -m app.setup")

    user = User(id=owner.id, email=owner.email, role=Role.USER)
    event = await create_event(
        db,
        user,
        CreateEventRequest.model_validate(
            {
                "title": "壓測情境 A",
                "description": "單一活動 10,000 個座位",
                "category": "壓測",
                "venue": "測試場館",
                "sale_starts_at": (owner.now - timedelta(minutes=1)).isoformat(),
                "sale_ends_at": (owner.now + timedelta(days=7)).isoformat(),
                "zones": [{"zone_code": code, "price": price} for code, price in zones.items()],
            }
        ),
    )
    seats = 0
    async with db.transaction() as connection:
        for zone_code in zones:
            seats += await generate_seats(
                connection,
                event_id=event.id,
                zone_code=zone_code,
                rows=rows,
                seats_per_row=SCENARIO_A_SEATS_PER_ROW,
            )
    await publish_event(db, user, event.id, event.version)
    return {"event_id": event.id, "seats": seats}


async def run(arguments: argparse.Namespace) -> dict[str, int]:
    database_url = Settings.load().database_url.get_secret_value()
    db = Database(database_url, application_name="tools", pool_size=1)
    try:
        if arguments.command == "scenario-a":
            return await create_scenario_a(db)
        async with db.transaction() as connection:
            seats = await generate_seats(
                connection,
                event_id=arguments.event_id,
                zone_code=arguments.zone,
                rows=arguments.rows,
                seats_per_row=arguments.seats_per_row,
            )
        return {"event_id": arguments.event_id, "seats": seats}
    finally:
        await db.close()


def _positive_integer(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 100_000:
        raise argparse.ArgumentTypeError("必須介於 1 與 100000 之間")
    return number


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.seats")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="為既有的草稿產生一個區域的座位")
    generate.add_argument("--event-id", type=int, required=True)
    generate.add_argument("--zone", required=True, help="區域代碼")
    generate.add_argument("--rows", type=_positive_integer, required=True)
    generate.add_argument("--seats-per-row", type=_positive_integer, required=True)
    commands.add_parser("scenario-a", help="建立並發布 10,000 個座位的活動")
    try:
        print(json.dumps(asyncio.run(run(parser.parse_args()))))
    except SeatGenerationError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
