"""註冊、登入、登出，以及憑證的立即失效（A1～A3、A13）。"""

import hashlib
import json
from datetime import timedelta

import asyncpg
import pytest
import time_machine

from app.modules.auth.roles import Role
from app.modules.auth.service import set_active, set_role
from tests.support.accounts import PASSWORD, create_user, log_in, sign_in
from tests.support.api import error_code, make_settings, running_api


async def is_signed_in(client) -> bool:
    response = await client.get("/auth/me")
    if response.status_code == 200:
        return True
    assert (response.status_code, error_code(response)) == (401, "unauthenticated")
    return False


async def test_register_then_log_in(api):
    account = {"email": "  New.User@Example.com ", "password": "a-long-password"}
    response = await api.client.post("/auth/register", json=account)
    assert response.status_code == 201
    registered = response.json()
    assert registered == {"id": registered["id"], "email": "new.user@example.com", "role": "user"}
    # 註冊後不會自動登入
    assert not await is_signed_in(api.client)

    account["email"] = "NEW.USER@example.com"
    response = await api.client.post("/auth/login", json=account)
    assert (response.status_code, response.json()) == (200, registered)
    response = await api.client.get("/auth/me")
    assert (response.status_code, response.json()) == (200, registered)


async def test_role_cannot_be_chosen_when_registering(api, sql):
    account = {"email": "a@example.com", "password": PASSWORD, "role": "admin"}
    response = await api.client.post("/auth/register", json=account)
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    assert await sql.fetchval("SELECT count(*) FROM users") == 0


async def test_registered_email_is_rejected(api):
    user = await create_user(api)
    response = await api.client.post(
        "/auth/register", json={"email": user.email.upper(), "password": PASSWORD}
    )
    assert (response.status_code, error_code(response)) == (409, "email_already_registered")


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"email": "not-an-email"}, "email"),
        ({"email": "a@localhost"}, "email"),
        ({"email": "a b@example.com"}, "email"),
        # 小寫的規則在 Python 與 PostgreSQL 不同，因此不接受 ASCII 以外的字元
        ({"email": "İ@example.com"}, "email"),
        ({"email": "a\x00@example.com"}, "email"),
        ({"email": f"{'a' * 250}@example.com"}, "email"),
        ({"email": None}, "email"),
        ({"password": "short"}, "password"),
        ({"password": "a" * 129}, "password"),
        ({"password": "\ud800" * 10}, "password"),
        ({"nickname": "x"}, "nickname"),
    ],
)
async def test_invalid_registration(api, change, field):
    account = {"email": "a@example.com", "password": PASSWORD} | change
    # 自行編碼：httpx 的 json 參數無法送出不成對的 surrogate
    response = await api.client.post(
        "/auth/register",
        content=json.dumps(account).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    [problem] = response.json()["error"]["details"]["fields"]
    assert problem["field"] == field
    assert problem["message"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [(content, (422, "validation_failed")) for content in (b"", b"{", b"[]", b"null", b'"text"')]
    + [(b"\xff", (400, "bad_request"))],
)
async def test_malformed_body(api, content, expected):
    response = await api.client.post(
        "/auth/login", content=content, headers={"Content-Type": "application/json"}
    )
    assert (response.status_code, error_code(response)) == expected


async def test_wrong_password_and_unknown_account_look_the_same(api):
    user = await create_user(api)
    answers = []
    for email, password in [(user.email, "wrong-password"), ("nobody@example.com", PASSWORD)]:
        response = await api.client.post("/auth/login", json={"email": email, "password": password})
        assert "Set-Cookie" not in response.headers
        body = response.json()["error"]
        answers.append((response.status_code, error_code(response), body["message"]))
    assert answers == [(401, "invalid_credentials", "帳號或密碼錯誤")] * 2


async def test_disabled_account_is_only_revealed_with_correct_password(api):
    user = await create_user(api)
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, user.id, False)

    credentials = {"email": user.email, "password": PASSWORD}
    response = await api.client.post("/auth/login", json=credentials)
    assert (response.status_code, error_code(response)) == (403, "account_disabled")
    assert "Set-Cookie" not in response.headers

    response = await api.client.post("/auth/login", json=credentials | {"password": "wrong"})
    assert (response.status_code, error_code(response)) == (401, "invalid_credentials")


async def test_session_cookie_attributes(api, database_url):
    user = await create_user(api)
    credentials = {"email": user.email, "password": PASSWORD}
    response = await api.client.post("/auth/login", json=credentials)
    attributes = response.headers["Set-Cookie"].lower().split("; ")
    assert attributes[0].startswith("session=")
    assert set(attributes[1:]) == {"httponly", "max-age=604800", "path=/", "samesite=lax"}

    settings = make_settings(database_url, session_cookie_secure=True, session_ttl_hours=1)
    async with running_api(settings) as secure_api:
        response = await secure_api.client.post("/auth/login", json=credentials)
    attributes = response.headers["Set-Cookie"].lower().split("; ")
    assert {"secure", "max-age=3600"} <= set(attributes)


@pytest.mark.parametrize("hours", [1, 168])
async def test_session_lifetime_is_enforced_by_the_database(database_url, sql, hours):
    """cookie 的期限可由客戶端竄改，因此資料庫也必須記錄到期時間（A15）。"""
    async with running_api(make_settings(database_url, session_ttl_hours=hours)) as api:
        await sign_in(api)
    lifetime = await sql.fetchval("SELECT expires_at - now() FROM sessions")
    assert timedelta(hours=hours, minutes=-1) < lifetime <= timedelta(hours=hours)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE users SET role = 'owner'",
        "UPDATE users SET email = 'User@example.com'",
        "UPDATE sessions SET token_hash = '\\x00'",
    ],
)
async def test_invalid_data_is_rejected_by_the_database(api, sql, statement):
    await sign_in(api)
    with pytest.raises(asyncpg.CheckViolationError):
        await sql.execute(statement)


async def test_only_the_hash_of_the_token_is_stored(api, sql):
    account = await sign_in(api)
    token = account.client.cookies["session"]
    stored = await sql.fetchval("SELECT token_hash FROM sessions")
    assert stored == hashlib.sha256(token.encode()).digest()


@pytest.mark.parametrize("token", ["", "unknown", "\u00e9", "a" * 5000])
async def test_unknown_token(api, token):
    response = await api.client.get(
        "/auth/me", headers={"Cookie": f"session={token}".encode("latin-1")}
    )
    assert (response.status_code, error_code(response)) == (401, "unauthenticated")


async def test_logout_only_affects_current_device(api):
    user = await create_user(api)
    phone, laptop = await log_in(api, user), await log_in(api, user)
    old_cookies = dict(phone.cookies)

    response = await phone.post("/auth/logout")
    assert (response.status_code, response.content) == (204, b"")
    assert "session" not in phone.cookies

    # 瀏覽器已刪除 cookie，因此以保留下來的舊憑證確認伺服器端真的失效
    phone.cookies.update(old_cookies)
    assert not await is_signed_in(phone)
    response = await phone.post("/auth/logout")
    assert (response.status_code, error_code(response)) == (401, "unauthenticated")
    assert await is_signed_in(laptop)


async def test_disabling_a_user_invalidates_every_session(api):
    user, other = await create_user(api), await sign_in(api)
    clients = [await log_in(api, user), await log_in(api, user)]
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, user.id, False)
    assert [await is_signed_in(client) for client in clients] == [False, False]
    assert await is_signed_in(other.client)

    # 重新啟用後必須重新登入，舊憑證不會恢復
    async with api.runtime.db.transaction() as connection:
        await set_active(connection, user.id, True)
    assert [await is_signed_in(client) for client in clients] == [False, False]
    assert await is_signed_in(await log_in(api, user))


async def test_changing_role_invalidates_every_session(api):
    user, other = await create_user(api), await sign_in(api)
    clients = [await log_in(api, user), await log_in(api, user)]
    async with api.runtime.db.transaction() as connection:
        await set_role(connection, user.id, Role.VIEWER)
    assert [await is_signed_in(client) for client in clients] == [False, False]
    assert await is_signed_in(other.client)

    response = await (await log_in(api, user)).get("/auth/me")
    assert response.json()["role"] == "viewer"


async def test_unchanged_role_and_status_keep_sessions(api):
    account = await sign_in(api)
    async with api.runtime.db.transaction() as connection:
        await set_role(connection, account.user.id, Role.USER)
        await set_active(connection, account.user.id, True)
    assert await is_signed_in(account.client)


async def test_invalidation_applies_to_other_replicas_immediately(api, database_url):
    account = await sign_in(api)
    async with running_api(make_settings(database_url)) as other_replica:
        browser = other_replica.new_client()
        browser.cookies.update(account.client.cookies)
        assert await is_signed_in(browser)
        await account.client.post("/auth/logout")
        assert not await is_signed_in(browser)


async def test_direct_changes_in_the_database_also_apply(api, sql):
    """即使沒有經過 set_active 與 set_role，仍以資料庫目前的狀態為準。"""
    account = await sign_in(api)
    await sql.execute("UPDATE users SET role = 'viewer' WHERE id = $1", account.user.id)
    assert (await account.client.get("/auth/me")).json()["role"] == "viewer"
    await sql.execute("UPDATE users SET is_active = false WHERE id = $1", account.user.id)
    assert not await is_signed_in(account.client)


@pytest.mark.parametrize("offset", ["-1 hour", "+1 hour"])
async def test_expiry_uses_the_database_clock(api, sql, offset):
    """應用程式的時鐘偏移一小時，結果必須不變。"""
    account = await sign_in(api)
    hours = int(offset.split()[0])
    now = await sql.fetchval("SELECT now()")
    with time_machine.travel(now.timestamp() + hours * 3600, tick=True):
        await sql.execute("UPDATE sessions SET expires_at = now() + interval '30 minutes'")
        assert await is_signed_in(account.client)
        await sql.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
        assert not await is_signed_in(account.client)


async def test_expired_sessions_are_removed_on_next_login(api, sql):
    user, other = await create_user(api), await sign_in(api)
    await log_in(api, user)
    await sql.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
    await log_in(api, user)
    counts = await sql.fetch("SELECT user_id, count(*) FROM sessions GROUP BY 1 ORDER BY 1")
    assert [tuple(row) for row in counts] == [(user.id, 1), (other.user.id, 1)]


async def test_passwords_and_tokens_are_never_logged(api, sql):
    # 標準輸出與資料庫來自同一筆紀錄（見 tests/unit/test_logs.py），因此只需檢查資料庫
    client = api.new_client()
    account = {"email": "a@example.com", "password": "very-secret-password"}
    await client.post("/auth/register", json=account)
    await client.post("/auth/register", json=account | {"email": "very-secret-password"})
    await client.post("/auth/login", json=account | {"password": "very-secret-wrong"})
    await client.post("/auth/login", json=account)
    token = client.cookies["session"]
    await client.get("/auth/me")
    await api.runtime.logs.flush()
    saved = await sql.fetchval("SELECT string_agg(service_logs::text, '') FROM service_logs")
    assert "/auth/me" in saved
    assert "very-secret" not in saved
    assert token not in saved


async def test_access_log_includes_user(api, sql):
    account = await sign_in(api, Role.VIEWER)
    await account.client.get("/auth/me", headers={"X-Request-ID": "req-1"})
    await api.runtime.logs.flush()
    payload = await sql.fetchval("SELECT payload FROM service_logs WHERE request_id = 'req-1'")
    assert json.loads(payload)["user_id"] == account.user.id
