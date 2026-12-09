"""登录态（P8）：token 与当前用户只存在 `st.session_state` 里。

为什么单独一层：
- `api_client.py` 与 `cache.py` 刻意不 import streamlit（单测要能打桩），
  所以 token 的读取被包成一个「提供者函数」，由入口 `app.py` 注入；
- 页面里到处 `st.session_state.get("jwt_token")` 容易拼错键名，集中在这里改一处即可。

键名约定：`jwt_token`（新）、`auth_user`（登录返回的 user 快照）、
`api_token` 作为 P7 旧键名的兼容读取（老会话不会因为改名被踢出去）。
"""

from __future__ import annotations

from typing import Any

TOKEN_KEY = "jwt_token"
LEGACY_TOKEN_KEY = "api_token"
USER_KEY = "auth_user"
FLASH_KEY = "auth_flash"


def current_token() -> str:
    import streamlit as st

    for key in (TOKEN_KEY, LEGACY_TOKEN_KEY):
        value = str(st.session_state.get(key) or "").strip()
        if value:
            return value
    return ""


def current_user() -> dict[str, Any]:
    import streamlit as st

    user = st.session_state.get(USER_KEY) or st.session_state.get("api_user") or {}
    return dict(user) if isinstance(user, dict) else {}


def is_admin() -> bool:
    return current_user().get("role") == "admin"


def sign_in(token: str, user: dict[str, Any] | None = None) -> None:
    """写入登录态；顺手清掉所有缓存数据，避免上一个账号的数据串到新账号。"""
    import streamlit as st

    from app.web.cache import invalidate

    st.session_state[TOKEN_KEY] = token
    st.session_state[USER_KEY] = dict(user or {})
    st.session_state.pop(LEGACY_TOKEN_KEY, None)
    st.session_state.pop("api_user", None)
    invalidate()


def sign_out() -> None:
    import streamlit as st

    from app.web.cache import invalidate

    for key in (TOKEN_KEY, LEGACY_TOKEN_KEY, USER_KEY, "api_user"):
        st.session_state.pop(key, None)
    invalidate()


def set_flash(text: str, tone: str = "info") -> None:
    """跨 rerun 的一次性提示（登录成功 / 登录过期 / 注册成功）。"""
    import streamlit as st

    st.session_state[FLASH_KEY] = {"text": text, "tone": tone}


def pop_flash() -> dict[str, str] | None:
    import streamlit as st

    value = st.session_state.pop(FLASH_KEY, None)
    if isinstance(value, dict) and value.get("text"):
        return {"text": str(value["text"]), "tone": str(value.get("tone") or "info")}
    return None
