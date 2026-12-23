"""系統性的授權測試：逐一檢查所有已註冊的路由，之後新增的端點會自動納入。

預期值取自 docs/API.md 的端點表，而不是程式中的宣告，因此宣告寫錯也會失敗。
這裡檢查登入與角色；建立者、訂單本人等物件層級的規則由各模組的測試負責。
即時連線以 `WS` 作為方法，與 docs/API.md 相同。
"""

import re
from dataclasses import dataclass
from functools import wraps

import httpx
import pytest
from fastapi import APIRouter, FastAPI, WebSocket

from app.api.app import API_PREFIX, create_app
from app.api.authorization import (
    WEBSOCKET_METHOD,
    SecuredRoute,
    create_router,
    ensure_routes_are_secured,
    public,
    registered_routes,
    requires,
    requires_login,
)
from app.modules.auth.roles import Role
from tests.support.accounts import create_user, log_in, sign_in
from tests.support.api import error_code, make_settings, running_api
from tests.support.api_spec import (
    DocumentedEndpoint,
    documented_endpoints,
    documented_public_endpoints,
)
from tests.support.streams import open_stream, serving, wait_for_close

# 只用來列出路由，不會連線
APP = create_app(make_settings("postgresql://unused@localhost/unused"))


@dataclass(frozen=True)
class RouteCase:
    method: str
    path: str

    @property
    def documented(self) -> DocumentedEndpoint | None:
        return documented_endpoints().get((self.method, self.path))

    @property
    def is_websocket(self) -> bool:
        return self.method == WEBSOCKET_METHOD

    @property
    def is_public(self) -> bool:
        return (self.method, self.path) in documented_public_endpoints()

    @property
    def requires_signature(self) -> bool:
        return self.documented is not None and self.documented.requires_signature

    @property
    def url(self) -> str:
        # 不存在的編號：通過角色檢查後得到 404 或 422，不會真的執行操作
        return re.sub(r"\{\w+\}", "999999999", self.path)


def route_cases(app: FastAPI) -> list[RouteCase]:
    cases = []
    for registered in registered_routes(app):
        # 沒有方法的路由（例如 mount）不可默默略過，否則不會產生任何測試
        assert registered.methods, f"{registered.path} 沒有對應的授權測試"
        cases += [
            RouteCase(method, registered.path.removeprefix(API_PREFIX))
            for method in sorted(registered.methods)
        ]
    return cases


CASES = route_cases(APP)
HTTP_CASES = [case for case in CASES if not case.is_websocket]
WEBSOCKET_CASES = [case for case in CASES if case.is_websocket]


def each(cases: list[RouteCase]) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("case", cases, ids=lambda case: f"{case.method} {case.path}")


async def send_anonymously(client: httpx.AsyncClient, case: RouteCase) -> httpx.Response:
    # 內容刻意不是合法的 JSON：沒有登入時必須在讀取內容之前就回覆 401，而不是 422
    return await client.request(
        case.method, case.url, content=b"{", headers={"Content-Type": "application/json"}
    )


def check_anonymous_response(case: RouteCase, response: httpx.Response) -> None:
    outcome = (response.status_code, error_code(response) if response.is_error else None)
    if case.requires_signature:
        # 簽章必須在解析內容之前驗證，因此也不可是 422
        assert outcome == (401, "invalid_signature")
    elif case.is_public:
        # 登入失敗也是 401，但 code 不同
        assert outcome[1] != "unauthenticated"
    else:
        assert outcome == (401, "unauthenticated")


def test_every_registered_route_is_listed():
    """列舉結果必須包含 OpenAPI 的所有端點，避免升級 FastAPI 後默默漏掉一部分。"""
    in_openapi = {
        (method.upper(), path.removeprefix(API_PREFIX))
        for path, operations in APP.openapi()["paths"].items()
        for method in operations
    }
    listed = {(case.method, case.path) for case in CASES}
    assert in_openapi
    assert in_openapi <= listed
    assert ("GET", "/health") in listed


def test_public_list_matches_the_endpoint_tables():
    """文件的兩處必須一致，否則下方的測試沒有可靠的依據。"""
    from_tables = {key for key, item in documented_endpoints().items() if item.is_public}
    assert documented_public_endpoints() - from_tables == {
        ("GET", "/health"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
    }
    assert from_tables <= documented_public_endpoints()


@each(CASES)
def test_route_declares_the_documented_access(case):
    access = next(
        registered.access
        for registered in registered_routes(APP)
        if registered.path == API_PREFIX + case.path and case.method in registered.methods
    )
    assert access is not None, "沒有宣告授權規則"
    if case.is_public:
        assert access.roles is None
        return
    assert case.documented is not None, "docs/API.md 沒有這個端點"
    assert access.roles == case.documented.roles


@each(HTTP_CASES)
async def test_anonymous_request_is_rejected_unless_listed_as_public(api, case):
    check_anonymous_response(case, await send_anonymously(api.client, case))


@pytest.mark.parametrize("role", Role)
@each([case for case in HTTP_CASES if not case.is_public])
async def test_role_is_enforced(api, case, role):
    user = await create_user(api, role)
    client = await log_in(api, user)
    assert case.documented is not None, "docs/API.md 沒有這個端點"
    response = await client.request(case.method, case.url)
    if role in case.documented.roles:
        assert response.status_code not in (401, 403), response.text
    else:
        assert (response.status_code, error_code(response)) == (403, "forbidden")


@each(WEBSOCKET_CASES)
async def test_anonymous_websocket_is_closed_with_4401(api, case):
    """所有即時連線都必須登入，並以前端可辨識的代碼關閉。"""
    assert not case.is_public
    async with serving(api) as server, open_stream(server, None, path=case.url) as connection:
        assert await wait_for_close(connection) == 4401


@pytest.mark.parametrize("role", Role)
@each(WEBSOCKET_CASES)
async def test_websocket_accepts_every_documented_role(api, case, role):
    assert case.documented is not None and role in case.documented.roles
    account = await sign_in(api, role)
    async with serving(api) as server, open_stream(server, account, path=case.url) as connection:
        # 通過登入的檢查，之後才因資源不存在而關閉
        assert await wait_for_close(connection) == 4404


# 以下確認這些檢查本身有效：刻意寫錯時必須被發現


def copy_function(function):
    """宣告會直接標記在函式上，因此每個測試使用各自的函式。"""

    @wraps(function)
    async def copied(*arguments, **options):
        return await function(*arguments, **options)

    return copied


async def undeclared():
    return {}


@public("測試")
async def declared():
    return {}


def test_missing_declaration_fails_at_startup():
    with pytest.raises(RuntimeError, match="沒有宣告授權規則"):
        create_router().get("/undeclared")(undeclared)
    app = create_app(make_settings("postgresql://unused@localhost/unused"))
    with pytest.raises(RuntimeError, match="沒有宣告授權規則"):
        app.get("/undeclared")(undeclared)


def test_declaration_above_the_route_decorator_fails_at_startup():
    # 順序寫反時，註冊路由的當下還沒有宣告
    with pytest.raises(RuntimeError, match="沒有宣告授權規則"):

        @requires_login
        @create_router().get("/wrong-order")
        async def wrong_order():
            return {}


@pytest.mark.parametrize("nested", [False, True])
def test_router_without_enforcement_fails_at_startup(nested):
    """使用一般的 APIRouter 時，即使有宣告也不會執行檢查。"""
    router = APIRouter()
    router.get("/unenforced")(declared)
    if nested:
        outer = create_router()
        outer.include_router(router)
        router = outer
    app = FastAPI(openapi_url=None)
    app.router.route_class = SecuredRoute
    app.include_router(router, prefix="/api")
    with pytest.raises(RuntimeError, match="/api/unenforced"):
        ensure_routes_are_secured(app)


def test_static_files_fail_at_startup(tmp_path):
    """`frontend()` 提供的檔案不經過授權檢查，也不會出現在路由清單中。"""
    app = FastAPI(openapi_url=None)
    app.frontend("/files", directory=tmp_path)
    with pytest.raises(RuntimeError, match="frontend"):
        ensure_routes_are_secured(app)
    router = create_router()
    router.frontend("/files", directory=tmp_path)
    app = FastAPI(openapi_url=None)
    app.include_router(router, prefix="/api")
    with pytest.raises(RuntimeError, match="frontend"):
        ensure_routes_are_secured(app)


async def test_routes_added_after_creation_are_checked_when_starting():
    settings = make_settings("postgresql://unused@localhost/unused")
    app = create_app(settings)
    app.mount("/api/v1/files", FastAPI())
    with pytest.raises(RuntimeError, match="/api/v1/files"):
        async with running_api(settings, app):
            pass


def test_routes_without_methods_are_not_skipped():
    app = FastAPI(openapi_url=None)
    app.mount("/files", FastAPI())
    with pytest.raises(AssertionError, match="/files"):
        route_cases(app)


async def stream(websocket: WebSocket):
    await websocket.accept()


def test_websocket_without_enforcement_fails_at_startup():
    """直接在 app 上註冊的即時連線即使有宣告，也不會執行檢查。"""
    app = create_app(make_settings("postgresql://unused@localhost/unused"))
    app.websocket("/stream")(requires_login(copy_function(stream)))
    assert (WEBSOCKET_METHOD, "/stream") in {(case.method, case.path) for case in route_cases(app)}
    with pytest.raises(RuntimeError, match="/stream"):
        ensure_routes_are_secured(app)


def test_undeclared_websocket_fails_at_startup():
    with pytest.raises(RuntimeError, match="沒有宣告授權規則"):
        create_router().websocket("/stream")(stream)


@pytest.mark.parametrize("access", [requires(Role.ADMIN), public("測試")])
def test_websocket_supports_only_requires_login(access):
    """沒有定義角色不符時的關閉代碼，因此不可使用其他宣告。"""
    with pytest.raises(RuntimeError, match="只支援 @requires_login"):
        create_router().websocket("/stream")(access(copy_function(stream)))


async def test_nested_websocket_is_still_enforced(database_url):
    """include_router 會重新建立 WebSocket 的路由，檢查不可因此消失。"""
    settings = make_settings(database_url)
    app = create_app(settings)
    inner, outer = create_router(prefix="/inner"), create_router(prefix="/outer")
    inner.websocket("/stream")(requires_login(copy_function(stream)))
    outer.include_router(inner)
    app.include_router(outer, prefix=API_PREFIX)
    ensure_routes_are_secured(app)
    async with (
        running_api(settings, app) as api,
        serving(api) as server,
        open_stream(server, None, path="/outer/inner/stream") as connection,
    ):
        assert await wait_for_close(connection) == 4401


async def test_callback_without_signature_check_is_detected(database_url):
    """不需登入的金流回呼若忘記驗證簽章，必須被發現。"""
    settings = make_settings(database_url)
    app = create_app(settings)
    [case] = [
        RouteCase(method, path)
        for (method, path), item in documented_endpoints().items()
        if item.requires_signature
    ]

    @app.post(API_PREFIX + "/unsigned")
    @public("測試")
    async def unsigned():
        return {}

    async with running_api(settings, app) as api:
        response = await api.client.post("/unsigned")
    with pytest.raises(AssertionError):
        check_anonymous_response(case, response)


def test_duplicate_declaration_is_rejected():
    with pytest.raises(ValueError, match="重複宣告"):
        requires(Role.ADMIN)(requires_login(lambda: None))


def test_new_routes_are_included_automatically():
    app = create_app(make_settings("postgresql://unused@localhost/unused"))
    router = create_router(prefix="/reports")

    @router.get("/{report_id}")
    @requires(Role.ADMIN)
    async def new_endpoint(report_id: int):
        return {}

    app.include_router(router, prefix=API_PREFIX)
    [added] = set(route_cases(app)) - set(CASES)
    assert (added.method, added.url) == ("GET", "/reports/999999999")
    # 不在文件中，因此 test_route_declares_the_documented_access 會失敗
    assert added.documented is None
    assert not added.is_public


async def test_large_body_is_not_read_before_authorization(database_url):
    """未登入的人不能讓後端接收大檔案。"""
    settings = make_settings(database_url)
    app = create_app(settings)

    @app.post("/api/v1/upload")
    @requires(Role.USER)
    async def upload(body: dict):
        return {}

    received = []

    async def body():
        received.append("第一段")
        yield b"{"

    async with running_api(settings, app) as api:
        response = await api.client.post("/upload", content=body())
    assert error_code(response) == "unauthenticated"
    assert received == []
