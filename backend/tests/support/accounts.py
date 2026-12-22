"""建立測試帳號並登入。"""

import itertools
from dataclasses import dataclass

import httpx

from app.modules.auth.passwords import hash_password
from app.modules.auth.roles import Role
from app.modules.auth.service import User, insert_user
from tests.support.api import RunningApi

PASSWORD = "correct-password"

_numbers = itertools.count(1)
_password_hash: str | None = None


@dataclass(frozen=True)
class Account:
    user: User
    # 已登入的 client
    client: httpx.AsyncClient


async def create_user(api: RunningApi, role: Role = Role.USER, email: str | None = None) -> User:
    global _password_hash
    if _password_hash is None:
        _password_hash = await hash_password(PASSWORD)
    async with api.runtime.db.transaction() as connection:
        user = await insert_user(
            connection,
            email=email or f"{role}-{next(_numbers)}@example.com",
            password_hash=_password_hash,
            role=role,
        )
    assert user is not None
    return user


async def log_in(api: RunningApi, user: User) -> httpx.AsyncClient:
    """以新的瀏覽器登入。"""
    client = api.new_client()
    response = await client.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return client


async def sign_in(api: RunningApi, role: Role = Role.USER) -> Account:
    """建立一個新帳號並登入。"""
    user = await create_user(api, role)
    return Account(user, await log_in(api, user))
