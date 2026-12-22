"""三種角色的測試帳號（PROBLEM.md「交付項目」）。"""

from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.auth.passwords import hash_password
from app.modules.auth.roles import Role
from app.modules.auth.service import insert_user

TEST_ACCOUNT_EMAILS: Mapping[Role, str] = {
    Role.ADMIN: "admin@example.com",
    Role.USER: "user@example.com",
    Role.VIEWER: "viewer@example.com",
}


async def ensure_test_accounts(connection: AsyncConnection, passwords: Mapping[Role, str]) -> None:
    """只建立不存在的帳號，不覆寫之後在系統內修改的角色與啟用狀態。"""
    result = await connection.execute(
        text("SELECT email FROM users WHERE email = ANY(:emails)"),
        {"emails": list(TEST_ACCOUNT_EMAILS.values())},
    )
    existing = set(result.scalars())
    for role, email in TEST_ACCOUNT_EMAILS.items():
        if email not in existing:
            await insert_user(
                connection,
                email=email,
                password_hash=await hash_password(passwords[role]),
                role=role,
            )
