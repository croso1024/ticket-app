"""準備壓測情境 A：建立活動、使用者與登入憑證，寫入 k6 讀取的檔案。用法見 loadtest/README.md。

    python -m app.tools.loadtest --users 3000 --output /results/scenario-a-input.json

憑證直接寫入資料庫，不經過登入的端點：密碼雜湊刻意設計得很耗 CPU，若在壓測中登入，量到的會是登入。
每次執行都建立新的活動，使用者則重複使用。輸出的檔案包含有效的登入憑證，不可提交至 repo。
"""

import argparse
import asyncio
import json
import secrets
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import Settings
from app.core.database import Database
from app.modules.auth.passwords import hash_password
from app.modules.auth.roles import Role
from app.modules.auth.service import create_session
from app.tools.seats import SeatGenerationError, create_scenario_a

EMAIL_PREFIX = "loadtest-"
SESSION_TTL_HOURS = 24


async def sign_in_users(connection: AsyncConnection, count: int) -> list[str]:
    """確保有 `count` 個壓測用的使用者，並各建立一個新的憑證。先前壓測的憑證會失效。"""
    emails = [f"{EMAIL_PREFIX}{number}@example.com" for number in range(1, count + 1)]
    # 沒有人知道這個密碼，這些帳號只能以此處建立的憑證使用
    password_hash = await hash_password(secrets.token_urlsafe(32))
    await connection.execute(
        text("""
            INSERT INTO users (email, password_hash, role)
            SELECT email, :password_hash, :role FROM unnest(CAST(:emails AS text[])) AS email
            ON CONFLICT (email) DO NOTHING
        """),
        {"emails": emails, "password_hash": password_hash, "role": Role.USER.value},
    )
    result = await connection.scalars(
        text("SELECT id FROM users WHERE email = ANY(CAST(:emails AS text[])) ORDER BY id"),
        {"emails": emails},
    )
    user_ids = list(result)
    await connection.execute(
        text("DELETE FROM sessions WHERE user_id = ANY(CAST(:user_ids AS bigint[]))"),
        {"user_ids": user_ids},
    )
    return [
        await create_session(connection, user_id, ttl_hours=SESSION_TTL_HOURS)
        for user_id in user_ids
    ]


async def prepare(db: Database, *, users: int, single_zone: bool) -> dict[str, Any]:
    """k6 需要的所有資料。"""
    event = await create_scenario_a(db, single_zone=single_zone)
    async with db.transaction() as connection:
        tokens = await sign_in_users(connection, users)
        zones = await connection.scalars(
            text("SELECT zone_code FROM event_zones WHERE event_id = :event_id ORDER BY zone_code"),
            event,
        )
        seat_ids = await connection.scalars(
            text("SELECT id FROM seats WHERE event_id = :event_id ORDER BY id"), event
        )
        return {
            "event_id": event["event_id"],
            "zones": list(zones),
            "seat_ids": list(seat_ids),
            "tokens": tokens,
        }


async def run(arguments: argparse.Namespace) -> dict[str, Any]:
    database_url = Settings.load().database_url.get_secret_value()
    db = Database(database_url, application_name="tools", pool_size=1)
    try:
        prepared = await prepare(db, users=arguments.users, single_zone=arguments.single_zone)
    finally:
        await db.close()
    arguments.output.write_text(json.dumps(prepared), encoding="utf-8")
    return {
        "event_id": prepared["event_id"],
        "zones": len(prepared["zones"]),
        "seats": len(prepared["seat_ids"]),
        "users": len(prepared["tokens"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.loadtest")
    parser.add_argument("--users", type=int, default=3000, help="虛擬使用者數，每人一個帳號")
    parser.add_argument("--single-zone", action="store_true", help="所有座位都在同一個區域")
    parser.add_argument("--output", type=Path, required=True)
    try:
        print(json.dumps(asyncio.run(run(parser.parse_args()))))
    except SeatGenerationError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
