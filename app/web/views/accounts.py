"""账号管理（P8，仅 admin）：用户列表 + 生成邀请码。

与「评测与设置」分开，是因为设置页是运维诊断，账号页是权限操作，
混在一起容易让管理员在错误上下文里点错按钮。

约定：
- 非 admin 进来只看到一句说明 + 返回按钮，不渲染任何写操作按钮；
- 生成邀请码后只用 `st.code()` 展示明文一次，并提示「发给新同事」；
- 停用/启用自己的账号由后端拦住（403），前端也不给这个按钮。
"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.auth_state import current_user, is_admin
from app.web.components import chips, kpis, page_head, panel_html, section
from app.web.config import WebConfig
from app.web.progress import flash, show_flash


def _role_text(role: str) -> str:
    return {"admin": "管理员", "user": "普通用户"}.get(role, role or "未知")


def _render_denied() -> None:
    page_head("账号管理", "只有管理员能查看用户与生成邀请码。")
    st.markdown(
        panel_html(
            "权限不足",
            '<div class="atm-line">当前账号不是管理员。需要开通请让管理员在「账号管理」里生成邀请码，'
            "再到登录页的「邀请码注册」创建自己的账号。</div>",
        ),
        unsafe_allow_html=True,
    )


def _render_users(api: MatchApi) -> None:
    section(
        "用户列表",
        "账号、角色与状态；停用后该用户手里的旧 token 会立刻失效；"
        "重置密码后旧口令与旧 token 同时作废。",
    )
    me = current_user()

    top_left, top_right = st.columns([1, 3])
    with top_left:
        if st.button("刷新", key="accounts-refresh", width="stretch"):
            st.session_state.pop("accounts_users", None)
            st.rerun()

    users = st.session_state.get("accounts_users")
    if users is None:
        try:
            users = api.users().get("users") or []
        except ApiError as exc:
            st.warning(exc.user_text())
            return
        st.session_state["accounts_users"] = users

    active = [item for item in users if item.get("is_active")]
    admins = [item for item in users if item.get("role") == "admin"]
    with top_right:
        kpis([(len(users), "账号总数"), (len(active), "在用"), (len(admins), "管理员")])

    for item in users:
        row, action = st.columns([4, 1.2])
        user_id = int(item.get("id") or 0)
        is_me = item.get("id") == me.get("id")
        username = str(item.get("username") or "?")
        display = str(item.get("display_name") or username)
        with row:
            chips(
                [
                    (username, "info"),
                    (_role_text(str(item.get("role") or "")), "accent" if item.get("role") == "admin" else "idle"),
                    ("在用" if item.get("is_active") else "已停用", "ok" if item.get("is_active") else "err"),
                ]
                + ([("显示名：" + display, "idle")] if display != username else [])
                + ([("当前登录", "idle")] if is_me else [])
            )
            st.caption(f'#{item.get("id")} · 创建于 {(item.get("created_at") or "")[:19].replace("T", " ")}（UTC）')
            with st.expander("修改显示名", expanded=False):
                new_name = st.text_input(
                    "显示名称（不影响登录名）",
                    value=display,
                    max_chars=32,
                    key=f"accounts-name-{user_id}",
                )
                if st.button("保存", key=f"accounts-name-save-{user_id}"):
                    try:
                        api.update_profile(user_id, new_name.strip())
                    except ApiError as exc:
                        st.warning(exc.user_text())
                    else:
                        st.session_state.pop("accounts_users", None)
                        flash("accounts", f"{username} 的显示名已改为 {new_name.strip()}")
                        st.rerun()
        with action:
            if is_me:
                st.caption("不可停用自己")
            elif st.button(
                "停用" if item.get("is_active") else "启用",
                key=f"accounts-toggle-{item.get('id')}",
                width="stretch",
            ):
                try:
                    api.set_user_status(user_id, not item.get("is_active"))
                except ApiError as exc:
                    st.warning(exc.user_text())
                else:
                    st.session_state.pop("accounts_users", None)
                    flash("accounts", f'{username} 已{"启用" if not item.get("is_active") else "停用"}')
                    st.rerun()
            # P10：重置密码（自己重置自己没意义，改密走「个人中心」）
            if not is_me and st.button("重置密码", key=f"accounts-reset-{user_id}", width="stretch"):
                try:
                    body = api.reset_user_password(user_id)
                except ApiError as exc:
                    st.warning(exc.user_text())
                else:
                    st.session_state[f"accounts-pwd-{user_id}"] = str(body.get("password") or "")
                    st.rerun()

        temp = st.session_state.get(f"accounts-pwd-{user_id}")
        if temp:
            st.caption(f"{username} 的临时密码（本次会话可见，复制后建议点「我已记下」清掉）：")
            st.code(temp, language=None)
            if st.button("我已记下", key=f"accounts-pwd-clear-{user_id}"):
                st.session_state.pop(f"accounts-pwd-{user_id}", None)
                st.rerun()


def _render_invite(api: MatchApi) -> None:
    section("生成邀请码", "一次有效：注册成功即作废，过期时间到了也作废。")
    left, right = st.columns([1, 1])
    with left:
        days = st.number_input(
            "有效期（天，0 = 永不过期）",
            min_value=0,
            max_value=365,
            value=7,
            key="accounts-invite-days",
        )
        if st.button("生成邀请码", type="primary", width="stretch", key="accounts-gen-invite"):
            try:
                body = api.create_invitation(expires_in_days=int(days) or None, count=1)
            except ApiError as exc:
                st.warning(exc.user_text())
            else:
                st.session_state["accounts_new_code"] = body["invitations"][0]
                st.rerun()
    with right:
        created = st.session_state.get("accounts_new_code") or {}
        if created:
            st.caption("新邀请码（只在这里显示，请复制后发给新同事）：")
            st.code(str(created.get("code") or ""), language=None)
            expires = created.get("expires_at")
            st.caption(
                f'有效期至 {str(expires)[:19].replace("T", " ")}（UTC）' if expires else "永不过期（仍是一次性）"
            )
            st.info("让对方打开登录页 →「邀请码注册」→ 填用户名、密码、这个码，即可创建普通用户账号。")
        else:
            st.caption("点左侧「生成邀请码」，生成的明文码会显示在这里。")


def render(api: MatchApi, config: WebConfig) -> None:
    if not is_admin():
        _render_denied()
        return

    page_head("账号管理", "用户、角色与邀请码；只有管理员能看到这个入口。")
    show_flash("accounts")
    _render_users(api)
    _render_invite(api)
