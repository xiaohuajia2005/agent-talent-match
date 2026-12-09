"""P7 鉴权与账号管理：登录、邀请码注册、越权拦截、停用即时生效。

约定：默认管理员 admin / 测试口令（conftest 注入的 AUTH_ADMIN_PASSWORD）由 conftest 在测试账号库里建好；
每个用例用 uuid 后缀造自己的用户名，互不干扰。
"""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app

# 测试口令由 conftest 注入（app.config 已不再提供任何默认口令）
ADMIN_PASSWORD = os.environ["AUTH_ADMIN_PASSWORD"]


def _name(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _login(client: TestClient, username: str, password: str):
    return client.post("/auth/login", json={"username": username, "password": password})


def _make_invite(admin_headers: dict[str, str], *, days: int | None = 7) -> str:
    payload: dict[str, object] = {"count": 1}
    if days is not None:
        payload["expires_in_days"] = days
    resp = TestClient(app, headers=admin_headers).post("/invitations", json=payload)
    assert resp.status_code == 201, resp.text
    return str(resp.json()["invitations"][0]["code"])


# ---------------------------------------------------------------- 401：未认证
@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/jobs"),
        ("get", "/talent"),
        ("get", "/match/reports?job_id=job-test0001"),
        ("post", "/match/recall"),
    ],
)
def test_business_routes_require_token(anon_client: TestClient, method: str, path: str) -> None:
    resp = getattr(anon_client, method)(path)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"
    assert resp.headers.get("WWW-Authenticate") == "Bearer"


def test_resume_download_requires_token(anon_client: TestClient) -> None:
    resp = anon_client.get("/talent/cand-cccccccc/resume")
    assert resp.status_code == 401


def test_healthz_stays_public(anon_client: TestClient) -> None:
    assert anon_client.get("/healthz").status_code == 200


def test_garbage_token_is_rejected(anon_client: TestClient) -> None:
    resp = anon_client.get("/jobs", headers={"Authorization": "Bearer not-a-jwt"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


# ---------------------------------------------------------------- 登录
def test_login_success_returns_token(anon_client: TestClient) -> None:
    resp = _login(anon_client, "admin", ADMIN_PASSWORD)
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["user"]["role"] == "admin"
    assert "password_hash" not in body["user"]

    me = anon_client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "admin"


def test_login_wrong_password(anon_client: TestClient) -> None:
    resp = _login(anon_client, "admin", "wrong-password")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_login_unknown_user_same_error_as_wrong_password(anon_client: TestClient) -> None:
    """不泄露「用户名是否存在」：两种失败给同一个错误码。"""
    resp = _login(anon_client, "no-such-user-xyz", "whatever")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_CREDENTIALS"


# ---------------------------------------------------------------- 注册
def test_register_without_invite_is_rejected(anon_client: TestClient) -> None:
    resp = anon_client.post(
        "/auth/register", json={"username": _name("noinvite"), "password": "pass1234"}
    )
    assert resp.status_code == 422  # invite_code 是必填字段


def test_register_with_bad_invite_is_rejected(anon_client: TestClient) -> None:
    resp = anon_client.post(
        "/auth/register",
        json={"username": _name("badinvite"), "password": "pass1234", "invite_code": "NOTEXIST12345"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVITE_INVALID"


def test_register_with_valid_invite_creates_user(anon_client: TestClient, admin_headers) -> None:
    code = _make_invite(admin_headers)
    username = _name("alice")
    resp = anon_client.post(
        "/auth/register", json={"username": username, "password": "pass1234", "invite_code": code}
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["user"]["role"] == "user"
    assert resp.json()["user"]["is_active"] is True

    # 新账号能直接登录，且只拿到 user 权限
    token = _login(anon_client, username, "pass1234").json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert anon_client.get("/auth/me", headers=headers).status_code == 200
    assert anon_client.get("/users", headers=headers).status_code == 403


def test_invite_code_cannot_be_reused(anon_client: TestClient, admin_headers) -> None:
    code = _make_invite(admin_headers)
    first = anon_client.post(
        "/auth/register",
        json={"username": _name("bob"), "password": "pass1234", "invite_code": code},
    )
    assert first.status_code == 201

    second = anon_client.post(
        "/auth/register",
        json={"username": _name("carol"), "password": "pass1234", "invite_code": code},
    )
    assert second.status_code == 400
    assert second.json()["error"]["code"] == "INVITE_USED"


def test_expired_invite_is_rejected(anon_client: TestClient, auth_store) -> None:
    """直接造一张过期码（接口只接受「N 天后过期」，测过期得绕过接口）。"""
    code = f"EXPIRED{uuid.uuid4().hex[:8].upper()}"
    auth_store.create_invitation(code, created_by="admin", expires_in_days=-1)
    resp = anon_client.post(
        "/auth/register",
        json={"username": _name("dave"), "password": "pass1234", "invite_code": code},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVITE_INVALID"


def test_register_duplicate_username_rejected(anon_client: TestClient, admin_headers) -> None:
    username = _name("dup")
    first = anon_client.post(
        "/auth/register",
        json={"username": username, "password": "pass1234", "invite_code": _make_invite(admin_headers)},
    )
    assert first.status_code == 201
    second = anon_client.post(
        "/auth/register",
        json={"username": username, "password": "pass1234", "invite_code": _make_invite(admin_headers)},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "USERNAME_TAKEN"


# ---------------------------------------------------------------- 越权
def test_normal_user_cannot_manage_users(anon_client: TestClient, admin_headers) -> None:
    username = _name("eve")
    code = _make_invite(admin_headers)
    anon_client.post(
        "/auth/register", json={"username": username, "password": "pass1234", "invite_code": code}
    )
    token = _login(anon_client, username, "pass1234").json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert anon_client.get("/users", headers=headers).status_code == 403
    assert anon_client.post("/invitations", json={}, headers=headers).status_code == 403
    assert (
        anon_client.patch("/users/1/status", json={"is_active": False}, headers=headers).status_code
        == 403
    )
    assert anon_client.get("/users", headers=headers).json()["error"]["code"] == "FORBIDDEN"


def test_admin_can_list_users_without_password_hash(authed_client: TestClient) -> None:
    resp = authed_client.get("/users")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] >= 1
    assert all("password_hash" not in user for user in body["users"])
    assert any(user["username"] == "admin" and user["role"] == "admin" for user in body["users"])


# ---------------------------------------------------------------- 停用
def test_disabled_user_loses_access_immediately(anon_client: TestClient, admin_headers) -> None:
    username = _name("frank")
    anon_client.post(
        "/auth/register",
        json={"username": username, "password": "pass1234", "invite_code": _make_invite(admin_headers)},
    )
    token = _login(anon_client, username, "pass1234").json()["access_token"]
    user_headers = {"Authorization": f"Bearer {token}"}
    assert anon_client.get("/auth/me", headers=user_headers).status_code == 200

    admin = TestClient(app, headers=admin_headers)
    users = {u["username"]: u for u in admin.get("/users").json()["users"]}
    user_id = users[username]["id"]

    patched = admin.patch(f"/users/{user_id}/status", json={"is_active": False})
    assert patched.status_code == 200
    assert patched.json()["user"]["is_active"] is False

    # 旧 token 未过期，但角色/状态以数据库为准 → 立刻 403
    assert anon_client.get("/auth/me", headers=user_headers).status_code == 403
    assert anon_client.get("/jobs", headers=user_headers).status_code == 403
    # 也登不进来
    assert _login(anon_client, username, "pass1234").status_code == 403

    admin.patch(f"/users/{user_id}/status", json={"is_active": True})
    assert anon_client.get("/auth/me", headers=user_headers).status_code == 200


def test_admin_cannot_disable_self(authed_client: TestClient) -> None:
    me = authed_client.get("/auth/me").json()["user"]
    resp = authed_client.patch(f"/users/{me['id']}/status", json={"is_active": False})
    assert resp.status_code == 403


def test_patch_unknown_user_returns_404(authed_client: TestClient) -> None:
    resp = authed_client.patch("/users/999999/status", json={"is_active": False})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "USER_NOT_FOUND"
