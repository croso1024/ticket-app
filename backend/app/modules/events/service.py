"""活動的建立、修改、發布、停售與刪除，以及其他模組共用的可見性與權限規則。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.checkpoints import Checkpoint, checkpoint
from app.core.database import Database
from app.core.errors import AppError, ErrorCode, field_error
from app.modules.auth.roles import Role
from app.modules.auth.service import User
from app.modules.events.models import CreateEventRequest, Event, SaleStatus, UpdateEventRequest
from app.modules.events.zones import replace_zones, save_zones
from app.modules.seat_import.active import ensure_no_active_import

# 發布後不可再修改（E1）
_DRAFT_ONLY_FIELDS = frozenset({"zones", "sale_starts_at", "sale_ends_at"})

# clock_timestamp() 每次呼叫的結果不同，因此只在子查詢取得一次
_CLOCK = "(SELECT clock_timestamp() AS server_time) AS clock"
# 判斷順序見 docs/API.md「活動」
_SALE_STATUS = """
    CASE
        WHEN events.status <> 'published' THEN 'not_published'
        WHEN clock.server_time >= events.sale_ends_at THEN 'ended'
        WHEN clock.server_time < events.sale_starts_at THEN 'not_started'
        ELSE 'on_sale'
    END
"""

# EventContent 的欄位。`clock` 必須提供 server_time
EVENT_COLUMNS = f"""
    events.id, events.title, events.description, events.category, events.venue,
    events.status, events.sale_starts_at, events.sale_ends_at, events.version,
    events.created_by, events.created_at,
    {_SALE_STATUS} AS sale_status,
    (
        SELECT json_agg(json_build_object('zone_code', zone_code, 'price', price) ORDER BY id)
        FROM event_zones WHERE event_id = events.id
    ) AS zones
"""

_SELECT_EVENT = text(f"""
    SELECT {EVENT_COLUMNS}, clock.server_time
    FROM events CROSS JOIN {_CLOCK}
    WHERE events.id = :id
""")

_SELECT_SALE_STATUS = f"""
    SELECT events.status, events.created_by, {_SALE_STATUS} AS sale_status
    FROM events CROSS JOIN {_CLOCK}
    WHERE events.id = :id
"""


async def create_event(db: Database, user: User, request: CreateEventRequest) -> Event:
    """建立草稿與其區域。"""
    async with db.transaction() as connection:
        event_id = await connection.scalar(
            text("""
                INSERT INTO events
                    (created_by, title, description, category, venue, sale_starts_at, sale_ends_at)
                VALUES
                    (:created_by, :title, :description, :category, :venue,
                     :sale_starts_at, :sale_ends_at)
                RETURNING id
            """),
            {"created_by": user.id, **request.model_dump(exclude={"zones"})},
        )
        await save_zones(connection, event_id, request.zones)
        event = await load_visible_event(connection, user, event_id)
    await checkpoint(Checkpoint.EVENT_CREATED)
    return event


async def get_event(db: Database, user: User, event_id: int) -> Event:
    async with db.autocommit() as connection:
        return await load_visible_event(connection, user, event_id)


async def update_event(
    db: Database, user: User, event_id: int, request: UpdateEventRequest
) -> Event:
    """修改有提供的欄位。檢查的順序見 E15。"""
    async with db.transaction() as connection:
        # 同時修改時於此排隊，後取得鎖的一方會發現 version 已改變
        await lock_event(connection, event_id)
        await checkpoint(Checkpoint.EVENT_UPDATE_LOCKED)
        event = await load_visible_event(connection, user, event_id)
        ensure_can_manage(user, event)
        if event.status == "published" and request.model_fields_set & _DRAFT_ONLY_FIELDS:
            raise AppError(ErrorCode.EVENT_ALREADY_PUBLISHED)
        _ensure_version(event, request.version)
        _ensure_sale_period(event, request)
        if request.zones is not None:
            # I2：匯入以開始時的區域檢查檔案
            await ensure_no_active_import(connection, event_id)
            await replace_zones(connection, event_id, request.zones)
        changes = request.model_dump(exclude_unset=True, exclude={"version", "zones"})
        # 欄位名稱來自 UpdateEventRequest 的定義，不是使用者的輸入
        assignments = "".join(f"{column} = :{column}, " for column in changes)
        await connection.execute(
            text(f"UPDATE events SET {assignments} version = version + 1 WHERE id = :id"),
            {"id": event_id, **changes},
        )
        return await load_visible_event(connection, user, event_id)


async def publish_event(
    db: Database, user: User, event_id: int, version: int
) -> tuple[Event, bool]:
    """發布草稿，回傳活動與這次是否真的發布。已發布時不做任何事，因此可安全地重送。"""
    async with db.transaction() as connection:
        await lock_event(connection, event_id)
        await checkpoint(Checkpoint.EVENT_PUBLISH_LOCKED)
        event = await load_visible_event(connection, user, event_id)
        ensure_can_manage(user, event)
        if event.status == "published":
            return event, False
        _ensure_version(event, version)
        # I1：建立匯入 job 時也會鎖定活動，兩者不會交錯
        await ensure_no_active_import(connection, event_id)
        if event.sale_ends_at <= event.server_time:
            raise AppError(ErrorCode.SALE_PERIOD_ENDED)
        if not await _has_seats(connection, event_id):
            raise AppError(ErrorCode.EVENT_HAS_NO_SEATS)
        await connection.execute(
            text("UPDATE events SET status = 'published', version = version + 1 WHERE id = :id"),
            {"id": event_id},
        )
        return await load_visible_event(connection, user, event_id), True


async def end_sale(db: Database, user: User, event_id: int) -> tuple[Event, bool]:
    """將售票結束時間改為現在（E3），回傳活動與這次是否真的結束。已結束時不做任何事。

    只供 Admin 使用，由端點的授權宣告檢查。使用 `lock_event`，因此不需等待進行中的下單（B30）。
    """
    async with db.transaction() as connection:
        await lock_event(connection, event_id)
        event = await load_visible_event(connection, user, event_id)
        if event.sale_status == "not_published":
            raise AppError(ErrorCode.SALE_NOT_OPEN, details={"reason": event.sale_status})
        if event.sale_status == "ended":
            return event, False
        await connection.execute(
            text("""
                UPDATE events SET sale_ends_at = clock_timestamp(), version = version + 1
                WHERE id = :id
            """),
            {"id": event_id},
        )
        return await load_visible_event(connection, user, event_id), True


async def delete_event(db: Database, user: User, event_id: int) -> None:
    """刪除活動，連同區域、座位與匯入紀錄。有過訂單時不可刪除，包含已取消與逾時的（E4）。"""
    async with db.transaction() as connection:
        ensure_can_manage(user, await load_visible_event(connection, user, event_id))
        # 熱賣時隨時都有下單持有活動的鎖，下方的 FOR UPDATE 可能一直等待，因此必須先檢查
        await _ensure_no_orders(connection, event_id)
        # `lock_event` 擋不住下單，因此使用更強的鎖
        locked_id = await connection.scalar(
            text("SELECT id FROM events WHERE id = :id FOR UPDATE"), {"id": event_id}
        )
        await checkpoint(Checkpoint.EVENT_DELETE_LOCKED)
        # 等待鎖的期間，活動可能已被刪除、已有訂單，或已開始匯入（I2）
        if locked_id is None:
            raise AppError(ErrorCode.NOT_FOUND)
        await _ensure_no_orders(connection, event_id)
        await ensure_no_active_import(connection, event_id)
        await connection.execute(text("DELETE FROM events WHERE id = :id"), {"id": event_id})


async def lock_event(connection: AsyncConnection, event_id: int) -> None:
    """鎖定活動直到 transaction 結束。活動不存在時不做任何事，由之後的讀取回覆 not_found。

    - 鎖定與讀取必須分成兩個敘述：同一個敘述讀到的時間可能早於取得鎖的時間，會漏算排隊期間。
    - 使用 NO KEY UPDATE：同樣互斥，但不會擋住新增訂單時對活動的外鍵檢查。
    """
    await connection.execute(
        text("SELECT id FROM events WHERE id = :id FOR NO KEY UPDATE"), {"id": event_id}
    )


async def load_visible_event(connection: AsyncConnection, user: User, event_id: int) -> Event:
    """活動不存在，或使用者無權得知其存在時，一律回覆 not_found。"""
    result = await connection.execute(_SELECT_EVENT, {"id": event_id})
    row = result.one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    event = Event.model_validate(row._mapping)
    if event.status == "draft" and not _can_manage(user, event):
        raise AppError(ErrorCode.NOT_FOUND)
    return event


async def ensure_on_sale(connection: AsyncConnection, user: User, event_id: int) -> None:
    """下單前檢查活動可見且在售票期間內，並防止活動在 transaction 結束前被刪除。

    KEY SHARE 不與 `lock_event` 衝突，因此修改活動與提前結束售票不會和下單互相等待。
    同時發生時，以這裡檢查的時間點為準（B30）。
    """
    result = await connection.execute(
        text(f"{_SELECT_SALE_STATUS} FOR KEY SHARE OF events"), {"id": event_id}
    )
    event = result.one_or_none()
    if event is None or (
        event.status == "draft" and not _is_manager(user, created_by=event.created_by)
    ):
        raise AppError(ErrorCode.NOT_FOUND)
    if event.sale_status != "on_sale":
        raise AppError(ErrorCode.SALE_NOT_OPEN, details={"reason": event.sale_status})


async def get_sale_status(connection: AsyncConnection, event_id: int) -> SaleStatus:
    """目前的售票狀態，以資料庫時間判斷。活動必須存在。"""
    result = await connection.execute(text(_SELECT_SALE_STATUS), {"id": event_id})
    return result.one().sale_status


def ensure_can_manage(user: User, event: Event) -> None:
    """修改、刪除、發布與匯入只限建立者與 Admin。"""
    if not _can_manage(user, event):
        raise AppError(ErrorCode.FORBIDDEN)


def _can_manage(user: User, event: Event) -> bool:
    return _is_manager(user, created_by=event.created_by)


def _is_manager(user: User, *, created_by: int) -> bool:
    # 建立者被改為 Viewer 後不再具有建立者的權限，也看不到自己的草稿
    return user.role is Role.ADMIN or (user.role is Role.USER and user.id == created_by)


def _ensure_version(event: Event, version: int) -> None:
    if event.version != version:
        raise AppError(ErrorCode.VERSION_CONFLICT, details={"current_version": event.version})


def _ensure_sale_period(event: Event, request: UpdateEventRequest) -> None:
    """只修改其中一個時間時，必須與另一個既有的時間比較。"""
    if request.sale_starts_at is None and request.sale_ends_at is None:
        # 未開賣就提前結束售票的活動，結束早於開始（E3），仍可修改標題等欄位
        return
    starts_at = request.sale_starts_at or event.sale_starts_at
    ends_at = request.sale_ends_at or event.sale_ends_at
    if ends_at <= starts_at:
        if request.sale_ends_at is None:
            raise field_error("sale_starts_at", "必須早於售票結束時間")
        raise field_error("sale_ends_at", "必須晚於開賣時間")


async def _ensure_no_orders(connection: AsyncConnection, event_id: int) -> None:
    has_orders = await connection.scalar(
        text("SELECT EXISTS (SELECT FROM orders WHERE event_id = :id)"), {"id": event_id}
    )
    if has_orders:
        raise AppError(ErrorCode.EVENT_HAS_ORDERS)


async def _has_seats(connection: AsyncConnection, event_id: int) -> bool:
    return bool(
        await connection.scalar(
            text("SELECT EXISTS (SELECT FROM seats WHERE event_id = :id)"), {"id": event_id}
        )
    )
