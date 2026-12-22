"""拒絕來自其他網站的請求（A14）。"""

import pytest

from tests.support.accounts import sign_in
from tests.support.api import ALLOWED_ORIGIN, error_code


@pytest.mark.parametrize("origin", [None, ALLOWED_ORIGIN, ALLOWED_ORIGIN.upper()])
async def test_allowed(api, origin):
    account = await sign_in(api)
    headers = {} if origin is None else {"Origin": origin}
    assert (await account.client.get("/auth/me", headers=headers)).status_code == 200


@pytest.mark.parametrize(
    "origin",
    ["https://evil.example.com", "http://localhost", "https://localhost:8080", "null", ""],
)
@pytest.mark.parametrize(("method", "path"), [("GET", "/auth/me"), ("POST", "/auth/logout")])
async def test_rejected_before_anything_else(api, origin, method, path):
    account = await sign_in(api)
    response = await account.client.request(method, path, headers={"Origin": origin})
    assert (response.status_code, error_code(response)) == (403, "forbidden")
    # 請求沒有被執行，憑證仍然有效
    assert (await account.client.get("/auth/me")).status_code == 200


async def test_origin_is_checked_before_login(api):
    response = await api.client.get("/auth/me", headers={"Origin": "https://evil.example.com"})
    assert (response.status_code, error_code(response)) == (403, "forbidden")


async def test_every_origin_header_must_be_allowed(api):
    headers = [("Origin", ALLOWED_ORIGIN), ("Origin", "https://evil.example.com")]
    response = await api.client.get("/health", headers=headers)
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("origin", "expected"),
    [("https://evil.example.com", "websocket.close"), (ALLOWED_ORIGIN, "reached")],
)
async def test_websocket_handshake(api, origin, expected):
    """即時連線在接受之前就拒絕，伺服器會以 403 回應握手。"""
    from app.api.origin import OriginMiddleware

    sent = []

    async def application(scope, receive, send):
        sent.append({"type": "reached"})

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    middleware = OriginMiddleware(application, allowed_origins=frozenset({ALLOWED_ORIGIN}))
    scope = {"type": "websocket", "headers": [(b"origin", origin.encode())]}
    await middleware(scope, receive, send)
    assert [message["type"] for message in sent] == [expected]
