"""个人中心（P10）：改显示名 + 改密码。

两条安全约定：
1. 改密码成功后服务端会把该账号的 token 版本 +1，手里这枚 token 已经作废，
   所以前端立刻 `sign_out()` 并回登录页——不假装还能继续用。
2. 只开放自助改密与改名；**没有**邮件/短信找回，忘记密码一律走管理员重置，
   登录页也写明了这一点，避免用户空找入口。
"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.auth_state import current_user, is_admin, set_flash, sign_out
from app.web.components import chips, page_head, panel_html, section
from app.web.config import WebConfig
from app.web.progress import flash, show_flash

# 登录页的密码输入框 key（app.py 里的 GATE_PASS_KEY）：改完密码得把它清掉，
# 否则回登录页时会带着上一个口令
GATE_PASS_KEY = "gate-password"


def _role_text(role: object) -> str:
    return {"admin": "管理员", "user": "普通用户"}.get(str(role or ""), str(role or "未知"))


def _render_identity(me: dict) -> None:
    username = str(me.get("username") or "未登录")
    display = str(me.get("display_name") or username)
    section("账号信息", "登录名是唯一凭据，改不了；显示名只影响界面上的称呼。")
    chips(
        [(username, "info"), (_role_text(me.get("role")), "accent" if is_admin() else "idle")]
        + ([("显示名：" + display, "idle")] if display != username else [])
    )
    if me.get("created_at"):
        st.caption(f'账号创建于 {str(me.get("created_at"))[:19].replace("T", " ")}（UTC）')


def _render_display_name(api: MatchApi, me: dict) -> None:
    section("显示名称", "只改界面上怎么称呼你，不影响登录。")
    current = str(me.get("display_name") or me.get("username") or "")
    with st.form("profile-name", clear_on_submit=False):
        name = st.text_input("显示名称", value=current, max_chars=32, key="profile-name-input")
        saved = st.form_submit_button("保存显示名称", width="stretch")
    if not saved:
        return
    if not name.strip():
        st.markdown(
            panel_html("提示", '<div class="atm-line">显示名称不能为空。</div>'),
            unsafe_allow_html=True,
        )
        return
    try:
        body = api.update_profile(int(me.get("id") or 0), name.strip())
    except ApiError as exc:
        st.warning(exc.user_text())
        return
    st.session_state["auth_user"] = {**me, **(body.get("user") or {})}
    flash("profile", "显示名称已更新")
    st.rerun()


def _render_password(api: MatchApi) -> None:
    section("修改密码", "改完会用新密码重新登录一次；其它设备上的旧登录也会立即失效。")
    with st.form("profile-password", clear_on_submit=True):
        old = st.text_input("旧密码", type="password", autocomplete="current-password")
        new = st.text_input("新密码", type="password", autocomplete="new-password", placeholder="至少 6 位")
        again = st.text_input("确认新密码", type="password", autocomplete="new-password")
        submitted = st.form_submit_button("修改密码", type="primary", width="stretch")
    if not submitted:
        return

    if not (old and new and again):
        st.warning("旧密码、新密码、确认新密码都要填")
        return
    if new != again:
        st.warning("两次输入的新密码不一致")
        return
    if len(new) < 6:
        st.warning("新密码至少 6 位")
        return
    if new == old:
        st.warning("新密码不能与旧密码相同")
        return

    try:
        api.change_password(old, new)
    except ApiError as exc:
        # 旧密码错是 400，不是 401，不会被全局 401 处理器踢走
        st.warning(exc.user_text())
        return

    sign_out()
    st.session_state.pop(GATE_PASS_KEY, None)
    # 这条提示要显示在登录卡片上，所以用登录态那套 flash（progress.flash 只在页面内显示）
    set_flash("密码修改成功，请重新登录", "ok")
    st.rerun()


def render(api: MatchApi, config: WebConfig) -> None:
    me = current_user()
    page_head(
        "个人中心",
        f'{me.get("display_name") or me.get("username") or "未登录"} · 改密码与显示名',
    )
    show_flash("profile")

    left, right = st.columns([1.15, 1])
    with left:
        _render_identity(me)
        _render_display_name(api, me)
    with right:
        _render_password(api)
        st.caption("忘记密码没有自助找回入口：请联系管理员在「账号管理」里重置。")
