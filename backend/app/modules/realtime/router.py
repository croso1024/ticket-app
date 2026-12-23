"""座位配置、座位狀態與即時連線的端點。"""

from typing import Annotated

from fastapi import Depends, Header, Request, Response, WebSocket
from pydantic import TypeAdapter, ValidationError

from app.api.authorization import SESSION_COOKIE, CurrentUserDep, create_router, requires_login
from app.api.dependencies import RuntimeDep
from app.api.responses import documented_errors
from app.api.schemas import ResourceId
from app.api.websocket import CloseCode, accept, accept_and_close
from app.core.errors import AppError, ErrorCode
from app.modules.auth.service import hash_token
from app.modules.events.service import get_event
from app.modules.realtime.hub import SeatEventHub, TooManyStreamsError
from app.modules.realtime.models import SeatLayout, SeatSnapshot
from app.modules.realtime.seat_maps import CompressedJson, SeatMaps
from app.modules.realtime.stream import relay
from app.runtime import Runtime

router = create_router(prefix="/events/{event_id}/seats", tags=["座位"])


async def _get_seat_maps(request: Request) -> SeatMaps:
    return request.app.state.seat_maps


SeatMapsDep = Annotated[SeatMaps, Depends(_get_seat_maps)]


@router.get(
    "/layout",
    summary="座位配置",
    response_model=SeatLayout,
    responses=documented_errors(ErrorCode.NOT_FOUND) | {304: {"description": "內容沒有改變"}},
)
@requires_login
async def get_seat_layout(
    event_id: ResourceId,
    user: CurrentUserDep,
    runtime: RuntimeDep,
    seat_maps: SeatMapsDep,
    request: Request,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """各區域的排與座位，發布後不再改變。

    已發布的活動帶有 `ETag`，瀏覽器每次以此確認，沒有改變時回覆 304，不重新傳送內容。
    """
    event = await get_event(runtime.db, user, event_id)
    is_published = event.status == "published"
    layout = await seat_maps.get_layout(event_id, is_published=is_published)
    if not is_published:
        return _json_response(request, layout)
    # 不可設定快取的期限：重新建立資料庫後活動編號會重複，瀏覽器會顯示另一場活動的座位
    headers = {"Cache-Control": "private, no-cache", "ETag": layout.etag}
    if if_none_match is not None and _matches(if_none_match, layout.etag):
        return Response(status_code=304, headers=headers)
    return _json_response(request, layout, headers)


@router.get(
    "/status",
    summary="座位狀態",
    response_model=SeatSnapshot,
    responses=documented_errors(ErrorCode.NOT_FOUND),
)
@requires_login
async def get_seat_status(
    event_id: ResourceId,
    user: CurrentUserDep,
    runtime: RuntimeDep,
    seat_maps: SeatMapsDep,
    request: Request,
) -> Response:
    """所有座位目前的狀態，以及對應的事件序號 `seq`。必須先建立即時連線再取得，才不會漏掉事件。"""
    await get_event(runtime.db, user, event_id)
    return _json_response(request, await seat_maps.get_status(event_id))


@router.websocket("/stream")
@requires_login
async def stream_seats(websocket: WebSocket) -> None:
    """即時座位事件。訊息格式與客戶端規則見 DESIGN.md「即時座位圖」。"""
    runtime: Runtime = websocket.app.state.runtime
    hub: SeatEventHub = websocket.app.state.seat_event_hub
    event = await get_event(runtime.db, websocket.state.user, _event_id(websocket))
    # 授權檢查已確認 cookie 存在
    token_hash = hash_token(websocket.cookies[SESSION_COOKIE])
    try:
        async with hub.subscribe(event.id, token_hash) as subscription:
            await accept(websocket)
            await relay(websocket, subscription, runtime.logs)
    except TooManyStreamsError:
        runtime.logs.warning("too_many_streams", connections=hub.connection_count)
        await accept_and_close(websocket, CloseCode.TRY_AGAIN_LATER)


def _event_id(websocket: WebSocket) -> int:
    """自行解析而不使用 FastAPI 的參數：後者格式錯誤時會直接拒絕握手，前端無法得知原因。"""
    try:
        return _RESOURCE_ID.validate_python(websocket.path_params["event_id"])
    except ValidationError:
        raise AppError(ErrorCode.NOT_FOUND) from None


_RESOURCE_ID = TypeAdapter(ResourceId)


def _json_response(
    request: Request, body: CompressedJson, headers: dict[str, str] | None = None
) -> Response:
    headers = {"Vary": "Accept-Encoding", **(headers or {})}
    accepted = request.headers.get("Accept-Encoding", "")
    if "gzip" not in accepted.lower():
        return Response(body.content, headers=headers, media_type="application/json")
    headers["Content-Encoding"] = "gzip"
    return Response(body.gzipped, headers=headers, media_type="application/json")


def _matches(if_none_match: str, etag: str) -> bool:
    """中間的伺服器可能加上 `W/`，代表內容相同但編碼可能不同，在此視為相符。"""
    candidates = {item.strip().removeprefix("W/") for item in if_none_match.split(",")}
    return etag in candidates or "*" in candidates
