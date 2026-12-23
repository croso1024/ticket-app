"""以宣告的方式標示端點的授權規則，並在讀取請求內容之前執行。

每個端點都必須在路由的 decorator 下方加上其中一種宣告：

    @router.post("/events", status_code=201)
    @requires(Role.ADMIN, Role.USER)
    async def create_event(user: CurrentUserDep, ...): ...

- `@requires(...)`：需要登入，且角色必須是其中之一。
- `@requires_login`：需要登入，不限角色。WebSocket 只能使用這一種。
- `@public(原因)`：不需登入。必須同時列入 docs/API.md「不需登入的端點」。

沒有宣告的端點在啟動時就會失敗。這裡只檢查登入與角色（docs/API.md「授權的判斷順序」第 2、3 項）；
草稿、建立者與訂單本人等物件層級的規則由各模組負責。
"""

from collections.abc import Awaitable, Callable, Coroutine, Iterator, Sequence
from dataclasses import dataclass
from functools import wraps
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Request, Response, WebSocket
from fastapi.params import Depends as DependsParameter
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts
from starlette.requests import HTTPConnection
from starlette.routing import BaseRoute

from app.api.websocket import close_with_error
from app.core.context import current_context
from app.core.errors import AppError, ErrorCode
from app.modules.auth.roles import Role
from app.modules.auth.service import User, find_user_by_token
from app.runtime import Runtime

SESSION_COOKIE = "session"

# 列舉路由時，代表即時連線的「方法」，與 docs/API.md 的寫法相同
WEBSOCKET_METHOD = "WS"

_ACCESS_ATTRIBUTE = "__access__"
_SECURED_ATTRIBUTE = "__secured__"

# 只在函式上加註宣告，不改變函式本身
Decorator = Callable[[Callable[..., Any]], Callable[..., Any]]


@dataclass(frozen=True, slots=True)
class Access:
    """`roles` 為 None 代表不需登入，此時 `public_reason` 說明原因。"""

    roles: frozenset[Role] | None
    public_reason: str | None = None


def requires(*roles: Role) -> Decorator:
    if not roles:
        raise ValueError("至少需要一種角色")
    return _declare(Access(frozenset(roles)))


def requires_login(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    return _declare(Access(frozenset(Role)))(endpoint)


def public(reason: str) -> Decorator:
    return _declare(Access(None, reason))


def declared_access(endpoint: object) -> Access | None:
    return getattr(endpoint, _ACCESS_ATTRIBUTE, None)


def _declare(access: Access) -> Decorator:
    def decorate(endpoint: Callable[..., Any]) -> Callable[..., Any]:
        if declared_access(endpoint) is not None:
            raise ValueError(f"{endpoint.__qualname__} 重複宣告授權規則")
        setattr(endpoint, _ACCESS_ATTRIBUTE, access)
        return endpoint

    return decorate


class SecuredRoute(APIRoute):
    """在 FastAPI 讀取請求內容與檢查欄位之前先檢查授權。

    不使用 dependency：FastAPI 會先讀完並解析請求內容才執行 dependency，
    未登入的人因此能讓後端接收大檔案，並先收到欄位錯誤而不是 401。
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        access = declared_access(self.endpoint)
        if access is None:
            raise RuntimeError(
                f"{self.path} 沒有宣告授權規則，"
                "請在路由的 decorator 下方加上 @requires、@requires_login 或 @public"
            )
        handler = super().get_route_handler()

        async def authorized_handler(request: Request) -> Response:
            await authorize(request, access)
            return await handler(request)

        return authorized_handler


class SecuredRouter(APIRouter):
    """讓 WebSocket 也在執行端點之前檢查授權。

    FastAPI 的 `route_class` 只用於 HTTP，且 include_router 會以端點的函式重新建立路由，
    自訂的 WebSocket 路由類別會因此默默失效。所以將檢查包在端點的函式外，無論如何重建都會執行。
    """

    def add_api_websocket_route(
        self,
        path: str,
        endpoint: Callable[..., Any],
        name: str | None = None,
        *,
        dependencies: Sequence[DependsParameter] | None = None,
    ) -> None:
        secured = _secure_websocket(path, endpoint)
        super().add_api_websocket_route(path, secured, name, dependencies=dependencies)


def _secure_websocket(
    path: str, endpoint: Callable[[WebSocket], Awaitable[None]]
) -> Callable[[WebSocket], Awaitable[None]]:
    access = declared_access(endpoint)
    if access is None:
        raise RuntimeError(
            f"{path} 沒有宣告授權規則，請在路由的 decorator 下方加上 @requires_login"
        )
    if access.roles != frozenset(Role):
        raise RuntimeError(f"{path} 為 WebSocket，只支援 @requires_login")

    @wraps(endpoint)
    async def secured(websocket: WebSocket) -> None:
        # 端點丟出的 AppError 也在此轉為關閉代碼：錯誤處理器的回應格式只適用於 HTTP
        try:
            await authorize(websocket, access)
            await endpoint(websocket)
        except AppError as error:
            await close_with_error(websocket, error.code)

    setattr(secured, _SECURED_ATTRIBUTE, True)
    return secured


def create_router(**options: Any) -> APIRouter:
    """所有端點都必須使用以此建立的 router。"""
    return SecuredRouter(route_class=SecuredRoute, **options)


async def authorize(connection: HTTPConnection, access: Access) -> User | None:
    """不符合時丟出 AppError。通過時保存使用者，供 `CurrentUserDep` 取得。"""
    if access.roles is None:
        return None
    runtime: Runtime = connection.app.state.runtime
    token = connection.cookies.get(SESSION_COOKIE)
    user = await find_user_by_token(runtime.db, token) if token else None
    if user is None:
        raise AppError(ErrorCode.UNAUTHENTICATED)
    context = current_context()
    if context is not None:
        context.user_id = user.id
    if user.role not in access.roles:
        raise AppError(ErrorCode.FORBIDDEN)
    connection.state.user = user
    return user


# 必須是 async，理由見 app/api/dependencies.py
async def _get_current_user(request: Request) -> User:
    return request.state.user


CurrentUserDep = Annotated[User, Depends(_get_current_user)]


@dataclass(frozen=True, slots=True)
class RegisteredRoute:
    path: str
    methods: frozenset[str]
    route: BaseRoute
    access: Access | None


def registered_routes(app: FastAPI) -> Iterator[RegisteredRoute]:
    """列出所有已註冊的路由，包含以 include_router 加入的。

    `app.routes` 只有最外層，被加入的 router 是其中的一項，因此不可直接走訪。
    """
    for context in iter_route_contexts(app.routes):
        is_websocket = isinstance(context.original_route, APIWebSocketRoute)
        yield RegisteredRoute(
            path=context.path or "",
            methods=frozenset({WEBSOCKET_METHOD} if is_websocket else context.methods or ()),
            route=context.original_route,
            access=declared_access(context.endpoint),
        )


def ensure_routes_are_secured(app: FastAPI) -> None:
    """不是由 create_router() 建立的路由即使有宣告也不會執行檢查，因此拒絕啟動。"""
    # 以 frontend() 提供的靜態檔案不在 app.routes 內，也沒有公開的列舉方式。
    # 升級 FastAPI 後若名稱改變，會在啟動與測試時失敗，不會默默略過
    if next(app.router._iter_low_priority_routes(), None) is not None:
        raise RuntimeError("不可使用 frontend()，靜態檔案由 Gateway 提供")
    for registered in registered_routes(app):
        if not _is_secured(registered.route):
            raise RuntimeError(f"{registered.path} 必須使用 create_router() 建立的 router")


def _is_secured(route: BaseRoute) -> bool:
    if isinstance(route, APIWebSocketRoute):
        return getattr(route.endpoint, _SECURED_ATTRIBUTE, False)
    return isinstance(route, SecuredRoute)
