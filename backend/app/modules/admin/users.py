"""使用者管理：列表，以及修改角色與狀態（A9、A10）。"""

from typing import Any

from sqlalchemy import text

from app.api.pagination import decode_cursor, encode_cursor
from app.core.checkpoints import Checkpoint, checkpoint
from app.core.database import Database
from app.core.errors import AppError, ErrorCode, field_error
from app.modules.admin.models import ManagedUser, ManagedUserList, UpdateUserRequest
from app.modules.auth.roles import Role
from app.modules.auth.service import User, set_active, set_role

_COLUMNS = "id, email, role, is_active, created_at"


async def list_users(
    db: Database,
    *,
    email_keyword: str | None,
    role: Role | None,
    is_active: bool | None,
    limit: int,
    cursor: str | None,
) -> ManagedUserList:
    """由新到舊。"""
    filters = {"q": email_keyword, "role": role, "is_active": is_active}
    query, parameters = build_list_query(
        email_keyword=email_keyword,
        role=role,
        is_active=is_active,
        # 多讀一筆，用來判斷是否還有下一頁
        limit=limit + 1,
        before_id=_last_id(decode_cursor(cursor, filters)) if cursor is not None else None,
    )
    async with db.autocommit() as connection:
        result = await connection.execute(text(query), parameters)
        users = [ManagedUser.model_validate(dict(row)) for row in result.mappings()]
    has_more = len(users) > limit
    users = users[:limit]
    return ManagedUserList(
        items=users, next_cursor=encode_cursor([users[-1].id], filters) if has_more else None
    )


def build_list_query(
    *,
    email_keyword: str | None,
    role: Role | None,
    is_active: bool | None,
    limit: int,
    before_id: int | None,
) -> tuple[str, dict[str, Any]]:
    conditions: list[str] = []
    parameters: dict[str, Any] = {"limit": limit}
    if email_keyword is not None:
        # email 一律以小寫保存。不使用 LIKE，關鍵字中的 % 與 _ 才會視為一般的文字
        conditions.append("strpos(email, lower(:keyword)) > 0")
        parameters["keyword"] = email_keyword
    if role is not None:
        conditions.append("role = :role")
        parameters["role"] = role.value
    if is_active is not None:
        conditions.append("is_active = :is_active")
        parameters["is_active"] = is_active
    if before_id is not None:
        conditions.append("id < :before_id")
        parameters["before_id"] = before_id
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return f"SELECT {_COLUMNS} FROM users {where} ORDER BY id DESC LIMIT :limit", parameters


async def update_user(
    db: Database, operator: User, user_id: int, changes: UpdateUserRequest
) -> ManagedUser:
    """修改角色與狀態，該使用者的所有憑證隨之失效（A3）。內容沒有改變時不影響憑證。"""
    if user_id == operator.id:
        raise AppError(ErrorCode.CANNOT_MODIFY_SELF)
    async with db.transaction() as connection:
        # 所有的修改依序執行。取得鎖之後才確認操作者的身分，必須是另一個敘述，才能讀到前一位
        # Admin 剛提交的變更。只依賴登入時的檢查，兩位 Admin 就能同時停用對方（A10）
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('manage_users', 0))")
        )
        await checkpoint(Checkpoint.USER_UPDATE_LOCKED)
        is_admin = await connection.scalar(
            text("SELECT role = 'admin' AND is_active FROM users WHERE id = :id"),
            {"id": operator.id},
        )
        if not is_admin:
            raise AppError(ErrorCode.FORBIDDEN)
        if changes.role is not None:
            await set_role(connection, user_id, changes.role)
        if changes.is_active is not None:
            await set_active(connection, user_id, changes.is_active)
        result = await connection.execute(
            text(f"SELECT {_COLUMNS} FROM users WHERE id = :id"), {"id": user_id}
        )
        row = result.mappings().one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        return ManagedUser.model_validate(dict(row))


def _last_id(position: list[Any]) -> int:
    match position:
        case [int(user_id)] if 0 < user_id < 2**63:
            return user_id
    raise field_error("cursor", "不是有效的 cursor")
