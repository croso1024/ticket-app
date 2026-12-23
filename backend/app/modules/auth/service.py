"""帳號、登入憑證，以及憑證的立即失效（A3）。

憑證是隨機 token，資料庫只存 SHA-256 雜湊值。每個請求都查詢一次，不使用快取，
因此登出、停用與修改角色都從下一個請求起生效。
"""

import hashlib
import secrets
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.database import Database
from app.core.errors import AppError, ErrorCode
from app.modules.auth.passwords import hash_password, verify_password
from app.modules.auth.roles import Role


@dataclass(frozen=True, slots=True)
class User:
    id: int
    email: str
    role: Role


async def register(db: Database, *, email: str, password: str) -> User:
    """自行註冊一律為 User（A1）。"""
    password_hash = await hash_password(password)
    async with db.transaction() as connection:
        user = await insert_user(
            connection, email=email, password_hash=password_hash, role=Role.USER
        )
    if user is None:
        raise AppError(ErrorCode.EMAIL_ALREADY_REGISTERED)
    return user


async def insert_user(
    connection: AsyncConnection, *, email: str, password_hash: str, role: Role
) -> User | None:
    """email 已存在時回傳 None。由唯一限制判斷，因此同時註冊也只有一方成功。"""
    result = await connection.execute(
        text("""
            INSERT INTO users (email, password_hash, role)
            VALUES (:email, :password_hash, :role)
            ON CONFLICT (email) DO NOTHING
            RETURNING id, email, role
        """),
        {"email": email, "password_hash": password_hash, "role": role.value},
    )
    row = result.one_or_none()
    return _user(row) if row is not None else None


async def log_in(db: Database, *, email: str, password: str, ttl_hours: int) -> tuple[User, str]:
    """驗證密碼並建立新的憑證，回傳使用者與 token。其他裝置的憑證不受影響（A2）。"""
    async with db.autocommit() as connection:
        result = await connection.execute(
            text("SELECT id, password_hash FROM users WHERE email = :email"), {"email": email}
        )
        account = result.one_or_none()

    password_hash = account.password_hash if account is not None else None
    if not await verify_password(password_hash, password) or account is None:
        raise AppError(ErrorCode.INVALID_CREDENTIALS)

    await checkpoint(Checkpoint.LOGIN_PASSWORD_VERIFIED)

    async with db.transaction() as connection:
        # 鎖住帳號再確認狀態。否則在驗證密碼期間停用帳號時，停用的一方刪不到這筆尚未建立的憑證，
        # 之後重新啟用帳號，這筆憑證就會恢復有效
        result = await connection.execute(
            text("SELECT id, email, role, is_active FROM users WHERE id = :id FOR SHARE"),
            {"id": account.id},
        )
        user = result.one()
        if not user.is_active:
            raise AppError(ErrorCode.ACCOUNT_DISABLED)
        await connection.execute(
            text("DELETE FROM sessions WHERE user_id = :id AND expires_at <= now()"),
            {"id": user.id},
        )
        token = await create_session(connection, user.id, ttl_hours=ttl_hours)
    return _user(user), token


async def create_session(connection: AsyncConnection, user_id: int, *, ttl_hours: int) -> str:
    """建立新的憑證並回傳 token。呼叫端須先確認身分與帳號狀態。"""
    token = secrets.token_urlsafe(32)
    await connection.execute(
        text("""
            INSERT INTO sessions (token_hash, user_id, expires_at)
            VALUES (:token_hash, :user_id, now() + make_interval(hours => :ttl_hours))
        """),
        {"token_hash": hash_token(token), "user_id": user_id, "ttl_hours": ttl_hours},
    )
    return token


async def log_out(db: Database, token: str) -> None:
    """只刪除這一個憑證（A2）。"""
    async with db.autocommit() as connection:
        await connection.execute(
            text("DELETE FROM sessions WHERE token_hash = :token_hash"),
            {"token_hash": hash_token(token)},
        )


async def find_user_by_token(db: Database, token: str) -> User | None:
    """憑證不存在、已到期或帳號已停用時回傳 None。每個需要登入的請求都會執行一次。"""
    async with db.autocommit() as connection:
        result = await connection.execute(
            text("""
                SELECT users.id, users.email, users.role
                FROM sessions
                JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = :token_hash
                  AND sessions.expires_at > now()
                  AND users.is_active
            """),
            {"token_hash": hash_token(token)},
        )
        row = result.one_or_none()
    return _user(row) if row is not None else None


async def find_valid_token_hashes(db: Database, token_hashes: Collection[bytes]) -> set[bytes]:
    """以一個查詢確認多個憑證，回傳仍有效的部分。條件與 `find_user_by_token` 相同。

    供即時連線使用：建立後不會再經過授權檢查，須定期確認（A4）。
    """
    async with db.autocommit() as connection:
        result = await connection.scalars(
            text("""
                SELECT sessions.token_hash
                FROM sessions
                JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = ANY(CAST(:token_hashes AS bytea[]))
                  AND sessions.expires_at > now()
                  AND users.is_active
            """),
            {"token_hashes": list(token_hashes)},
        )
        return set(result)


async def set_role(connection: AsyncConnection, user_id: int, role: Role) -> None:
    """修改角色，並在同一個 transaction 刪除此使用者的所有憑證（A3）。角色相同時不做任何事。

    只負責資料的變更。操作者的檢查（A9、A10）由使用者管理的端點負責（docs/PLAN.md 第 9 項）。
    """
    result = await connection.execute(
        text("UPDATE users SET role = :role WHERE id = :id AND role <> :role RETURNING id"),
        {"id": user_id, "role": role.value},
    )
    if result.one_or_none() is not None:
        await _delete_all_sessions(connection, user_id)


async def set_active(connection: AsyncConnection, user_id: int, is_active: bool) -> None:
    """停用或啟用帳號。規則與 `set_role` 相同。"""
    result = await connection.execute(
        text("""
            UPDATE users SET is_active = :is_active
            WHERE id = :id AND is_active <> :is_active RETURNING id
        """),
        {"id": user_id, "is_active": is_active},
    )
    if result.one_or_none() is not None:
        await _delete_all_sessions(connection, user_id)


async def _delete_all_sessions(connection: AsyncConnection, user_id: int) -> None:
    await connection.execute(text("DELETE FROM sessions WHERE user_id = :id"), {"id": user_id})


def hash_token(token: str) -> bytes:
    # token 本身就是 256 位元的隨機值，無法列舉，因此不需要 salt 或緩慢的雜湊
    return hashlib.sha256(token.encode("utf-8", "replace")).digest()


def _user(row: Row) -> User:
    return User(id=row.id, email=row.email, role=Role(row.role))
