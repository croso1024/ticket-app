"""使用者列表，以及修改角色與狀態。"""

import pytest

from app.modules.auth.roles import Role
from tests.support.accounts import PASSWORD, create_user, sign_in
from tests.support.api import error_code


@pytest.fixture
async def admin(api):
    return await sign_in(api, Role.ADMIN)


async def listed(admin, query: str = "") -> list[str]:
    response = await admin.client.get(f"/admin/users?{query}")
    assert response.status_code == 200, response.text
    return [item["email"] for item in response.json()["items"]]


async def test_list(api, admin):
    user = await create_user(api, Role.VIEWER, "viewer@example.com")
    response = await admin.client.get("/admin/users")
    body = response.json()
    assert body["next_cursor"] is None
    # 由新到舊，且不包含密碼
    assert [item["id"] for item in body["items"]] == [user.id, admin.user.id]
    created_at = body["items"][0].pop("created_at")
    assert created_at.endswith("Z")
    assert body["items"][0] == {
        "id": user.id,
        "email": "viewer@example.com",
        "role": "viewer",
        "is_active": True,
    }


async def test_filters(api, admin, sql):
    await create_user(api, Role.USER, "a_b@one.com")
    await create_user(api, Role.USER, "axb@two.com")
    await create_user(api, Role.VIEWER, "viewer@two.com")
    await sql.execute("UPDATE users SET is_active = false WHERE email = 'axb@two.com'")
    # 關鍵字不分大小寫，且 _ 與 % 不是萬用字元
    assert await listed(admin, "q=TWO.com") == ["viewer@two.com", "axb@two.com"]
    assert await listed(admin, "q=a_b") == ["a_b@one.com"]
    assert await listed(admin, "q=%25") == []
    assert await listed(admin, "role=viewer") == ["viewer@two.com"]
    assert await listed(admin, "is_active=false") == ["axb@two.com"]
    assert await listed(admin, "q=two&role=user&is_active=true") == []


async def test_pages(api, admin):
    users = [admin.user, *[await create_user(api) for _ in range(4)]]
    emails, query = [], "limit=2"
    for _ in range(3):
        body = (await admin.client.get(f"/admin/users?{query}")).json()
        emails += [item["email"] for item in body["items"]]
        query = f"limit=2&cursor={body['next_cursor']}"
    assert body["next_cursor"] is None
    assert emails == [user.email for user in reversed(users)]


@pytest.mark.parametrize("query", ["q=", "role=owner", "is_active=maybe", "limit=0", "cursor=x"])
async def test_invalid_query(admin, query):
    response = await admin.client.get(f"/admin/users?{query}")
    assert (response.status_code, error_code(response)) == (422, "validation_failed")


async def test_cursor_belongs_to_the_filters(api, admin):
    await create_user(api)
    cursor = (await admin.client.get("/admin/users?limit=1")).json()["next_cursor"]
    response = await admin.client.get(f"/admin/users?limit=1&role=user&cursor={cursor}")
    assert (response.status_code, error_code(response)) == (422, "validation_failed")


async def test_changing_the_role(api, admin):
    """舊的憑證立即失效，重新登入後才使用新的角色（A3）。"""
    account = await sign_in(api)
    response = await admin.client.patch(f"/admin/users/{account.user.id}", json={"role": "viewer"})
    assert response.status_code == 200, response.text
    assert (response.json()["role"], response.json()["is_active"]) == ("viewer", True)
    assert (await account.client.get("/auth/me")).status_code == 401
    credentials = {"email": account.user.email, "password": PASSWORD}
    assert (await api.client.post("/auth/login", json=credentials)).json()["role"] == "viewer"


async def test_disabling_and_enabling(api, admin):
    account = await sign_in(api)
    path = f"/admin/users/{account.user.id}"
    credentials = {"email": account.user.email, "password": PASSWORD}
    response = await admin.client.patch(path, json={"is_active": False})
    assert (response.status_code, response.json()["is_active"]) == (200, False)
    assert (await account.client.get("/auth/me")).status_code == 401
    assert error_code(await api.client.post("/auth/login", json=credentials)) == "account_disabled"

    response = await admin.client.patch(path, json={"is_active": True, "role": "admin"})
    assert (response.json()["is_active"], response.json()["role"]) == (True, "admin")
    # 停用前的憑證不會恢復
    assert (await account.client.get("/auth/me")).status_code == 401
    assert (await api.client.post("/auth/login", json=credentials)).status_code == 200


async def test_same_content_keeps_the_session(api, admin):
    account = await sign_in(api)
    response = await admin.client.patch(
        f"/admin/users/{account.user.id}", json={"role": "user", "is_active": True}
    )
    assert response.status_code == 200
    assert (await account.client.get("/auth/me")).status_code == 200


@pytest.mark.parametrize("change", [{"is_active": False}, {"role": "user"}, {"role": "admin"}])
async def test_admin_cannot_modify_themselves(admin, change):
    response = await admin.client.patch(f"/admin/users/{admin.user.id}", json=change)
    assert (response.status_code, error_code(response)) == (403, "cannot_modify_self")
    assert (await admin.client.get("/auth/me")).json()["role"] == "admin"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"role": None},
        {"role": "owner"},
        {"is_active": None},
        {"is_active": "false"},
        {"is_active": 0},
        {"is_active": False, "email": "new@example.com"},
    ],
)
async def test_invalid_change(api, admin, body):
    account = await sign_in(api)
    response = await admin.client.patch(f"/admin/users/{account.user.id}", json=body)
    assert (response.status_code, error_code(response)) == (422, "validation_failed")
    assert (await account.client.get("/auth/me")).status_code == 200


async def test_unknown_user(admin):
    response = await admin.client.patch("/admin/users/999", json={"role": "user"})
    assert (response.status_code, error_code(response)) == (404, "not_found")
