"""P8 前端鉴权单测：token 注入、401 抛出、会话态读写。

全部打桩：不联网、不起 Streamlit 运行时（`st.session_state` 用普通 dict 顶替）。
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from app.web import auth_state
from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig

BASE = "http://127.0.0.1:8080"
# 测试口令由 conftest 注入（app.config 已不再提供默认口令）
ADMIN_PASSWORD = os.environ["AUTH_ADMIN_PASSWORD"]


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = ""

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, responses: list[FakeResponse] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, *, timeout=None, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        if not self.responses:
            return FakeResponse(200, {"ok": True})
        return self.responses.pop(0)


def _api(session: FakeSession, **kwargs: Any) -> MatchApi:
    return MatchApi(BASE, session=session, config=WebConfig(api_base_url=BASE), **kwargs)


# ---------------------------------------------------------------- token 注入
def test_token_provider_header_is_read_per_request() -> None:
    """每次请求都现读 provider：登录/退出后不用重建客户端。"""
    state = {"jwt_token": "tok-first"}
    session = FakeSession([FakeResponse(200, {"jobs": []}), FakeResponse(200, {"jobs": []})])
    api = _api(session, token_provider=lambda: state["jwt_token"])

    api.jobs()
    state["jwt_token"] = "tok-second"
    api.jobs()

    assert session.calls[0]["kwargs"]["headers"]["Authorization"] == "Bearer tok-first"
    assert session.calls[1]["kwargs"]["headers"]["Authorization"] == "Bearer tok-second"


def test_token_provider_beats_constructor_token() -> None:
    session = FakeSession()
    api = _api(session, token="from-env", token_provider=lambda: "from-session")

    api.jobs()

    assert session.calls[0]["kwargs"]["headers"]["Authorization"] == "Bearer from-session"


def test_empty_provider_falls_back_to_constructor_token() -> None:
    session = FakeSession()
    api = _api(session, token="from-env", token_provider=lambda: "")

    api.jobs()

    assert session.calls[0]["kwargs"]["headers"]["Authorization"] == "Bearer from-env"


def test_no_token_sends_no_authorization_header() -> None:
    session = FakeSession()
    api = _api(session)

    api.healthz()

    headers = session.calls[0]["kwargs"].get("headers") or {}
    assert "Authorization" not in headers


def test_login_stores_token_for_following_requests() -> None:
    payload = {"access_token": "tok-login", "user": {"username": "admin", "role": "admin"}}
    session = FakeSession([FakeResponse(200, payload)])
    api = _api(session)

    body = api.login("admin", ADMIN_PASSWORD)
    api.me()

    assert body["user"]["role"] == "admin"
    assert session.calls[0]["kwargs"]["json"] == {"username": "admin", "password": ADMIN_PASSWORD}
    assert session.calls[1]["kwargs"]["headers"]["Authorization"] == "Bearer tok-login"


def test_login_without_access_token_raises() -> None:
    session = FakeSession([FakeResponse(200, {"user": {}})])

    with pytest.raises(ApiError):
        _api(session).login("admin", ADMIN_PASSWORD)


def test_register_posts_invite_code_without_auth_header() -> None:
    session = FakeSession([FakeResponse(201, {"user": {"username": "newbie"}})])

    _api(session).register("newbie", "pass1234", "CODE-123")

    call = session.calls[0]
    assert call["url"].endswith("/auth/register")
    assert call["kwargs"]["json"] == {
        "username": "newbie",
        "password": "pass1234",
        "invite_code": "CODE-123",
    }
    assert "Authorization" not in (call["kwargs"].get("headers") or {})


# ---------------------------------------------------------------- 401 / 403
def test_401_surfaces_as_api_error_with_status() -> None:
    payload = {"error": {"code": "UNAUTHORIZED", "message": "登录已过期或凭证无效"}}
    session = FakeSession([FakeResponse(401, payload)])

    with pytest.raises(ApiError) as exc:
        _api(session, token="expired").users()

    assert exc.value.status_code == 401
    assert exc.value.code == "UNAUTHORIZED"


def test_403_forbidden_keeps_status() -> None:
    payload = {"error": {"code": "FORBIDDEN", "message": "需要管理员权限"}}
    session = FakeSession([FakeResponse(403, payload)])

    with pytest.raises(ApiError) as exc:
        _api(session, token="user-token").users()

    assert exc.value.status_code == 403


# ---------------------------------------------------------------- 会话态
@pytest.fixture()
def fake_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {}
    monkeypatch.setattr("streamlit.session_state", state, raising=False)
    return state


def test_sign_in_writes_token_and_user(fake_state: dict[str, Any]) -> None:
    auth_state.sign_in("tok-abc", {"username": "admin", "role": "admin"})

    assert fake_state[auth_state.TOKEN_KEY] == "tok-abc"
    assert auth_state.current_token() == "tok-abc"
    assert auth_state.is_admin() is True


def test_legacy_api_token_still_readable(fake_state: dict[str, Any]) -> None:
    fake_state["api_token"] = "old-token"
    fake_state["api_user"] = {"username": "alice", "role": "user"}

    assert auth_state.current_token() == "old-token"
    assert auth_state.current_user()["username"] == "alice"
    assert auth_state.is_admin() is False


def test_sign_out_clears_everything(fake_state: dict[str, Any]) -> None:
    auth_state.sign_in("tok-abc", {"username": "admin", "role": "admin"})
    fake_state["api_token"] = "stale"

    auth_state.sign_out()

    assert auth_state.current_token() == ""
    assert auth_state.current_user() == {}
    assert "api_token" not in fake_state


def test_flash_is_one_shot(fake_state: dict[str, Any]) -> None:
    auth_state.set_flash("登录已过期，请重新登录", "warn")

    assert auth_state.pop_flash() == {"text": "登录已过期，请重新登录", "tone": "warn"}
    assert auth_state.pop_flash() is None


def test_flash_ignores_empty_text(fake_state: dict[str, Any]) -> None:
    fake_state[auth_state.FLASH_KEY] = {"text": "", "tone": "warn"}

    assert auth_state.pop_flash() is None
