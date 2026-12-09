"""P10 账号安全与生命周期：自助改密、管理员重置、改显示名、旧 token 作废。

约定同 test_auth.py：默认管理员 admin / 测试口令（conftest 注入）由 conftest 建好；每个用例自己造
带 uuid 后缀的普通用户，绝不改 admin 的口令（`admin_token` 是 session 级 fixture，
改了会拖垮其它用例）。
"""

from __future__ import annotations

import os
import uuid

from fastapi.testclient import TestClient

from app.main import app

ADMIN_PASSWORD = os.environ["AUTH_ADMIN_PASSWORD"]


def _name(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _login(client: TestClient, username: str, password: str):
    return client.post("/auth/login", json={"username": username, "password": password})


def _new_user(anon: TestClient, admin_headers: dict[str, str], prefix: str, password: str = "pass1234"):
    """造一个能登录的普通用户，返回 (username, password, token, headers)。"""
    code = TestClient(app, headers=admin_headers).post("/invitations", json={"count": 1}).json()
    username = _name(prefix)
    created = anon.post(
        "/auth/register",
        json={"username": username, "password": password, "invite_code": code["invitations"][0]["code"]},
    )
    assert created.status_code == 201, created.text
    token = _login(anon, username, password).json()["access_token"]
    return username, password, token, {"Authorization": f"Bearer {token}"}


def _user_id(admin_headers: dict[str, str], username: str) -> int:
    users = TestClient(app, headers=admin_headers).get("/users").json()["users"]
    return int(next(item["id"] for item in users if item["username"] == username))


# ---------------------------------------------------------------- 自助改密
def test_change_password_then_old_token_is_revoked(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    username, old_password, old_token, headers = _new_user(anon_client, admin_headers, "pwd")
    assert anon_client.get("/auth/me", headers=headers).status_code == 200

    resp = anon_client.patch(
        "/auth/password",
        json={"old_password": old_password, "new_password": "newpass5678"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["must_relogin"] is True

    # 新口令可登录
    fresh = _login(anon_client, username, "newpass5678")
    assert fresh.status_code == 200
    # 旧口令登不进来
    assert _login(anon_client, username, old_password).status_code == 401
    # 旧 token 虽然没过期、签名也对，但 token_version 变了 → 401
    stale = anon_client.get("/auth/me", headers=headers)
    assert stale.status_code == 401
    assert "密码已变更" in stale.json()["error"]["message"]

    # 新 token 正常可用
    new_headers = {"Authorization": f"Bearer {fresh.json()['access_token']}"}
    assert anon_client.get("/auth/me", headers=new_headers).status_code == 200


def test_change_password_rejects_wrong_old_password(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    username, password, _token, headers = _new_user(anon_client, admin_headers, "pwdwrong")
    resp = anon_client.patch(
        "/auth/password",
        json={"old_password": "not-my-password", "new_password": "newpass5678"},
        headers=headers,
    )
    # 400 而不是 401：401 会被前端当成登录过期，把用户莫名踢下线
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "PASSWORD_MISMATCH"
    # 口令没被改动
    assert _login(anon_client, username, password).status_code == 200
    assert anon_client.get("/auth/me", headers=headers).status_code == 200


def test_change_password_rejects_same_or_short_password(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    _username, password, _token, headers = _new_user(anon_client, admin_headers, "pwddup")
    same = anon_client.patch(
        "/auth/password",
        json={"old_password": password, "new_password": password},
        headers=headers,
    )
    assert same.status_code == 422
    short = anon_client.patch(
        "/auth/password",
        json={"old_password": password, "new_password": "12345"},
        headers=headers,
    )
    assert short.status_code == 422


def test_change_password_requires_login(anon_client: TestClient) -> None:
    resp = anon_client.patch("/auth/password", json={"old_password": "a", "new_password": "bbbbbb"})
    assert resp.status_code == 401


# ---------------------------------------------------------------- 管理员重置
def test_admin_reset_generates_eight_char_temp_password(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    username, old_password, _token, headers = _new_user(anon_client, admin_headers, "reset")
    user_id = _user_id(admin_headers, username)

    admin = TestClient(app, headers=admin_headers)
    resp = admin.patch(f"/users/{user_id}/reset_password")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    temp = body["password"]
    assert len(temp) == 8
    assert body["user"]["username"] == username

    # 临时口令能登录，旧口令与旧 token 都失效
    assert _login(anon_client, username, temp).status_code == 200
    assert _login(anon_client, username, old_password).status_code == 401
    assert anon_client.get("/auth/me", headers=headers).status_code == 401


def test_admin_reset_with_explicit_password(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    username, _password, _token, _headers = _new_user(anon_client, admin_headers, "reset2")
    user_id = _user_id(admin_headers, username)
    admin = TestClient(app, headers=admin_headers)
    resp = admin.patch(f"/users/{user_id}/reset_password", json={"new_password": "handover9988"})
    assert resp.status_code == 200
    assert resp.json()["password"] == "handover9988"
    assert _login(anon_client, username, "handover9988").status_code == 200


def test_admin_cannot_reset_own_password(authed_client: TestClient) -> None:
    me = authed_client.get("/auth/me").json()["user"]
    resp = authed_client.patch(f"/users/{me['id']}/reset_password")
    assert resp.status_code == 403
    # 自己改要走 PATCH /auth/password，admin 的口令不该被动过
    assert _login(TestClient(app), "admin", ADMIN_PASSWORD).status_code == 200


def test_reset_requires_admin_and_known_user(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    username, _password, _token, headers = _new_user(anon_client, admin_headers, "reset403")
    target_id = _user_id(admin_headers, username)
    # 普通用户不能重置别人
    assert anon_client.patch(f"/users/{target_id}/reset_password", headers=headers).status_code == 403
    # 管理员重置不存在的用户 → 404
    admin = TestClient(app, headers=admin_headers)
    missing = admin.patch("/users/999999/reset_password")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "USER_NOT_FOUND"


# ---------------------------------------------------------------- 显示名
def test_user_can_rename_self_but_not_username(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    username, _password, _token, headers = _new_user(anon_client, admin_headers, "rename")
    user_id = _user_id(admin_headers, username)

    resp = anon_client.patch(
        f"/users/{user_id}/profile", json={"display_name": "李四（产品）"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    user = resp.json()["user"]
    assert user["display_name"] == "李四（产品）"
    assert user["username"] == username  # 登录名不变

    # /auth/me 与用户列表都能读到新显示名
    assert anon_client.get("/auth/me", headers=headers).json()["user"]["display_name"] == "李四（产品）"
    listed = TestClient(app, headers=admin_headers).get("/users").json()["users"]
    assert next(item for item in listed if item["id"] == user_id)["display_name"] == "李四（产品）"
    # 登录凭据仍然是原 username
    assert _login(anon_client, username, _password).status_code == 200


def test_rename_permissions_and_validation(
    anon_client: TestClient, admin_headers: dict[str, str]
) -> None:
    _mine, _p1, _t1, mine_headers = _new_user(anon_client, admin_headers, "rn_me")
    other, _p2, _t2, _other_headers = _new_user(anon_client, admin_headers, "rn_other")
    other_id = _user_id(admin_headers, other)

    # 普通用户改别人 → 403
    denied = anon_client.patch(
        f"/users/{other_id}/profile", json={"display_name": "越权改名"}, headers=mine_headers
    )
    assert denied.status_code == 403
    # 管理员可以改别人
    admin = TestClient(app, headers=admin_headers)
    ok = admin.patch(f"/users/{other_id}/profile", json={"display_name": "王五"})
    assert ok.status_code == 200 and ok.json()["user"]["display_name"] == "王五"
    # 空白名 → 422
    blank = anon_client.patch(
        f"/users/{other_id}/profile", json={"display_name": "   "}, headers=mine_headers
    )
    assert blank.status_code in (403, 422)
    assert admin.patch(f"/users/{other_id}/profile", json={"display_name": "   "}).status_code == 422


def test_profile_requires_login(anon_client: TestClient) -> None:
    assert anon_client.patch("/users/1/profile", json={"display_name": "x"}).status_code == 401
