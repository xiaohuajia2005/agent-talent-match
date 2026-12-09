"""P5-V2 演示前端入口：`streamlit run app/web/app.py --server.port 8502`（或 `.\\run_web.ps1`）。

信息结构（V2 蓝灰版）：
- 首页 = 岗位管理：岗位卡片列表，点「查看 JD 详情」进二级页，可返回；
- 人才库 = 通讯录：按岗位切 tab、左侧 A-Z 索引、人物卡片（LLM 评分 + 匹配度进度条）；
- 侧栏 5 个入口（岗位管理 / 人才库 / 简历入库 / 匹配中心 / 评测与设置），
  匹配中心内部再分「执行匹配 / 候选结果 / 报告审批」，避免入口挤成一排；
- P8：未登录只渲染「登录 / 邀请码注册」双 Tab 卡片，侧栏与业务页全部隐藏；
  登录后侧栏底下有「欢迎，xxx + 退出登录」，admin 额外多一个「账号管理」；
- 侧栏收起后留 10px 热区，鼠标移入自动展开，不会「收起来就回不来」。
"""

from __future__ import annotations

import html
import sys
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent

# `streamlit run app/web/app.py` 会把脚本所在目录插到 sys.path 最前，而该目录里有同名
# app.py，会让 `import app` 解析成单文件模块，报 "'app' is not a package"。
# 这里做一次确定性修正：项目根置顶 + 摘掉脚本目录，保证 `app` 始终解析为包。
_root, _script_dir = str(PROJECT_ROOT), str(SCRIPT_DIR)
sys.path[:] = [p for p in sys.path if p not in (_root, _script_dir)]
sys.path.insert(0, _root)
if "app" in sys.modules and not hasattr(sys.modules["app"], "__path__"):
    del sys.modules["app"]  # 兜底：清掉可能已被误解析的 `app` 模块

from app.web.api_client import ApiError, MatchApi, set_unauthorized_handler  # noqa: E402
from app.web.auth_state import (  # noqa: E402
    current_token,
    current_user,
    is_admin,
    pop_flash,
    set_flash,
    sign_in,
    sign_out,
)
from app.web.components import TONE_COLORS, inject_theme  # noqa: E402
from app.web.config import WebConfig  # noqa: E402
from app.web.views import (  # noqa: E402
    accounts,
    jobs,
    profile,
    resume,
    shell,
    talent,
)

PAGES = {
    "岗位管理": jobs.render,
    "人才库": talent.render,
    "简历入库": resume.render,
    "匹配中心": shell.match_center,
    "评测与设置": shell.eval_settings,
    "账号管理": accounts.render,
    "个人中心": profile.render,
}

# 侧栏顺序 + 每项的 CSS 钩子（图标与悬停说明都挂在 .st-key-nav-* 上，见 streamlit_custom.css）
NAV_ITEMS = [
    ("岗位管理", "nav-jobs"),
    ("人才库", "nav-talent"),
    ("简历入库", "nav-resume"),
    ("匹配中心", "nav-match"),
    ("评测与设置", "nav-settings"),
]

# 旧会话/旧代码里的页面名 → 新入口；括号里是落在「匹配中心 / 评测与设置」的哪个子页
_ALIASES = {
    "首页": "岗位管理",
    "首页介绍": "岗位管理",
    "简历上传": "简历入库",
    "智能匹配": "匹配中心",
    "JD 录入与召回": "匹配中心",
    "JD 录入 & 人才库检索": "匹配中心",
    "匹配结果": "匹配中心",
    "候选结果列表": "匹配中心",
    "候选人列表": "匹配中心",
    "报告与审批": "匹配中心",
    "匹配报告与人工审批": "匹配中心",
    "评测": "评测与设置",
    "评测面板": "评测与设置",
    "设置": "评测与设置",
    "用户管理": "账号管理",
    "邀请码": "账号管理",
    "个人中心": "个人中心",
    "修改密码": "个人中心",
    "账号设置": "个人中心",
}
_TAB_HINTS = {
    "智能匹配": "执行匹配",
    "JD 录入与召回": "执行匹配",
    "JD 录入 & 人才库检索": "执行匹配",
    "匹配结果": "候选结果",
    "候选结果列表": "候选结果",
    "候选人列表": "候选结果",
    "报告与审批": "报告审批",
    "匹配报告与人工审批": "报告审批",
    "评测": "评测",
    "评测面板": "评测",
    "设置": "设置",
}

# 登录表单的控件键：固定 key 才能让「注册成功 → 账号预填」和「退出 → 再登录」都留着输入值
GATE_USER_KEY = "gate-username"
GATE_PASS_KEY = "gate-password"

# 未登录时把侧栏（含折叠把手与热区）彻底藏掉：只剩一张居中的登录卡片
GATE_CSS = """
section[data-testid="stSidebar"], .atm-side-hot { display: none !important; }
.atm-gate { text-align: center; margin: 6vh auto 14px; }
.atm-gate__brand { display: inline-flex; align-items: center; gap: 10px; }
.atm-gate__mark {
  width: 34px; height: 34px; border-radius: 10px; background: var(--v2-blue, #2563EB);
  color: #fff; font-weight: 800; font-size: .95rem; display: inline-flex;
  align-items: center; justify-content: center; letter-spacing: .02em;
}
.atm-gate__name { font-size: 1.45rem; font-weight: 800; color: var(--v2-ink, #0F172A); }
.atm-gate__sub { margin-top: 6px; font-size: .86rem; color: var(--v2-ink-3, #64748B); }
.atm-gate__msg {
  margin: 10px 0 12px; padding: 10px 14px; border: 1px solid; border-radius: 10px;
  font-size: .86rem; line-height: 1.5; white-space: pre-wrap;
}
.st-key-gate-card {
  background: #FFFFFF; border: 1px solid var(--v2-line, #E2E8F0); border-radius: 14px;
  box-shadow: 0 10px 30px rgba(15,23,42,.06); padding: 18px 22px 22px;
}
.st-key-gate-card .stTabs [data-testid="stTab"] { padding: 7px 6px; }
.atm-gate__hint {
  margin-top: 12px; padding-top: 10px; border-top: 1px dashed var(--v2-line, #E2E8F0);
  font-size: .78rem; color: var(--v2-ink-3, #64748B); line-height: 1.6; text-align: center;
}
"""

# 侧栏账号区：登录后也要生效，所以不能塞进只在未登录时注入的 GATE_CSS
ACCOUNT_CSS = """
.atm-side-sep { margin: 14px 0 8px; border-top: 1px solid rgba(226,232,240,.18); }
.atm-side-user {
  display: flex; align-items: center; gap: 8px; flex-wrap: nowrap;
  padding: 7px 10px; border-radius: 10px; background: rgba(255,255,255,.06);
  font-size: .86rem; color: #E2E8F0; line-height: 1.3;
}
.atm-side-user__name {
  flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.atm-side-user__role {
  flex: 0 0 auto; font-size: .72rem; padding: 2px 7px; border-radius: 999px;
  background: rgba(37,99,235,.22); color: #BFDBFE; white-space: nowrap;
}
"""


def _resolve_page() -> str:
    """页面状态：刚点过侧栏链接就以 URL 为准，否则以 session_state 为准。

    侧栏是 `<a href="?page=...">`，点击后 Streamlit 会保留会话再 rerun，
    所以不能用「session_state 无条件优先」，否则点了菜单不跳转。
    """
    url_page = st.query_params.get("page")
    if url_page and url_page != st.session_state.get("_page_seen"):
        raw = str(url_page)  # 用户刚点了侧栏链接（或浏览器前进/后退）
    else:
        raw = str(st.session_state.get("page") or url_page or "岗位管理")

    tab = _TAB_HINTS.get(raw)
    if tab:
        st.session_state["match_tab" if tab != "设置" and tab != "评测" else "eval_tab"] = tab

    page = _ALIASES.get(raw, raw)
    return page if page in PAGES else "岗位管理"


def _goto(name: str) -> None:
    """侧栏点击回调：只改会话里的页面，不触发整页刷新（保住召回结果等上下文）。"""
    st.session_state["page"] = name


def _secrets_map() -> dict[str, object]:
    """把 Streamlit secrets 拉平成 dict 交给 WebConfig；没有 secrets 文件时静默返回空。"""
    try:
        return dict(st.secrets)
    except Exception:  # noqa: BLE001 - 本地开发通常没有 secrets.toml，不该因此报错
        return {}


# ---------- P8 登录态与路由守卫 ----------
def _token(config: WebConfig) -> str:
    """会话里的 token 优先；其次环境变量 ATM_API_TOKEN（无界面部署用）。"""
    return current_token() or str(config.api_token or "").strip()


def _token_provider(config: WebConfig):
    """交给 MatchApi 的取值函数：每次请求都读一次会话，登录/退出后无需重建客户端。"""

    def _read() -> str:
        return _token(config)

    return _read


def _api(config: WebConfig) -> MatchApi:
    return MatchApi(
        st.session_state.get("api_base_url", config.api_base_url),
        config=config,
        token_provider=_token_provider(config),
        on_unauthorized=_handle_expired,
    )


def _gate_message(text: str, tone: str = "info") -> None:
    """登录页自绘提示条：不用 st.error 的默认大红字，改成蓝灰卡片里的语义色。"""
    bg, fg, border = TONE_COLORS.get(tone, TONE_COLORS["info"])
    st.markdown(
        f'<div class="atm-gate__msg" style="background:{bg};color:{fg};border-color:{border}">'
        f"{html.escape(text)}</div>",
        unsafe_allow_html=True,
    )


def _render_gate(config: WebConfig) -> None:
    """未登录：隐藏侧栏与业务内容，只画「登录 / 邀请码注册」双 Tab 卡片。"""
    flash = pop_flash()

    st.markdown(
        '<div class="atm-gate">'
        '<div class="atm-gate__brand"><span class="atm-gate__mark">AI</span>'
        '<span class="atm-gate__name">人才匹配</span></div>'
        '<div class="atm-gate__sub">简历 · JD · 可解释匹配 · 邀请制</div>'
        "</div>",
        unsafe_allow_html=True,
    )

    left, mid, right = st.columns([1, 1.25, 1])
    with mid, st.container(key="gate-card"):
        if flash:
            _gate_message(flash["text"], flash["tone"])
        login_tab, register_tab = st.tabs(["登录", "邀请码注册"])

        with login_tab:
            prefill = str(st.session_state.pop("gate_prefill_username", "") or "")
            if prefill:
                # 注册成功回来：把新账号灌进输入框，清掉旧密码，避免带着上一个人的密码提交
                st.session_state[GATE_USER_KEY] = prefill
                st.session_state[GATE_PASS_KEY] = ""
                st.caption(f"账号 {prefill} 已创建，填密码即可登录。")
            st.session_state.setdefault(GATE_USER_KEY, "admin")
            with st.form("gate-login", clear_on_submit=False):
                username = st.text_input("账号", key=GATE_USER_KEY, autocomplete="username")
                password = st.text_input("密码", key=GATE_PASS_KEY, type="password", autocomplete="current-password")
                submitted = st.form_submit_button("登录", type="primary", width="stretch")
            if submitted:
                api = _api(config)
                try:
                    with st.status("正在登录…", expanded=False) as status:
                        body = api.login(username.strip(), password)
                        user = body.get("user") or {}
                        status.update(label=f"登录成功：{user.get('username')}", state="complete")
                except ApiError as exc:
                    _gate_message(exc.user_text(), "err")
                else:
                    st.session_state["api_base_url"] = config.api_base_url
                    sign_in(body["access_token"], user)
                    set_flash(f"欢迎回来，{user.get('username') or username}（{_role_label(user.get('role'))}）", "ok")
                    st.rerun()

        with register_tab:
            st.caption("邀请码由管理员在「账号管理」里生成，一次有效；注册得到的是普通用户账号。")
            with st.form("gate-register", clear_on_submit=False):
                new_user = st.text_input("用户名", autocomplete="username", placeholder="3–32 位字母/数字/_.-")
                new_pass = st.text_input("密码", type="password", autocomplete="new-password", placeholder="至少 6 位")
                new_pass2 = st.text_input("确认密码", type="password", autocomplete="new-password")
                invite = st.text_input("邀请码", placeholder="例如 A5RLWHP3SFP5ZWWS")
                registered = st.form_submit_button("注册", width="stretch")
            if registered:
                if new_pass != new_pass2:
                    _gate_message("两次输入的密码不一致", "err")
                elif not (new_user.strip() and new_pass and invite.strip()):
                    _gate_message("用户名、密码、邀请码都要填", "err")
                else:
                    api = _api(config)
                    try:
                        api.register(new_user.strip(), new_pass, invite.strip())
                    except ApiError as exc:
                        _gate_message(exc.user_text(), "err")
                    else:
                        st.session_state["gate_prefill_username"] = new_user.strip()
                        set_flash("注册成功，请切换到「登录」Tab 登录", "ok")
                        st.rerun()

        # 没有自助找回：把兜底路径写在卡片里，免得用户到处找「忘记密码」
        st.markdown(
            '<div class="atm-gate__hint">忘记密码？请联系系统管理员重置（登录后也可在「个人中心」自己改）。</div>',
            unsafe_allow_html=True,
        )


def _role_label(role: object) -> str:
    return {"admin": "管理员", "user": "普通用户"}.get(str(role or ""), str(role or "未登录"))


def _sidebar(api_base_default: str, page: str, can_admin: bool) -> None:
    with st.sidebar:
        st.markdown(
            '<div class="atm-brand">'
            '<div><span class="atm-brand__mark">AI</span>'
            '<span class="atm-brand__name">人才匹配</span></div>'
            '<div class="atm-brand__sub">简历 · JD · 可解释匹配</div>'
            "</div>",
            unsafe_allow_html=True,
        )
        for name, key in NAV_ITEMS:
            st.button(
                name,
                key=key,
                type="primary" if name == page else "secondary",
                width="stretch",
                on_click=_goto,
                args=(name,),
            )
        if can_admin:
            st.button(
                "账号管理",
                key="nav-accounts",
                type="primary" if page == "账号管理" else "secondary",
                width="stretch",
                on_click=_goto,
                args=("账号管理",),
            )

        # 账号区放在菜单下面：欢迎语 + 角色 + 个人中心 + 退出，位置固定不随页面漂移
        user = current_user()
        st.markdown('<div class="atm-side-sep"></div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="atm-side-user">'
            f'<span class="atm-side-user__name">欢迎，{html.escape(str(user.get("display_name") or user.get("username") or "未登录"))}</span>'
            f'<span class="atm-side-user__role">{html.escape(_role_label(user.get("role")))}</span></div>',
            unsafe_allow_html=True,
        )
        # P10：个人中心（改密码 / 改显示名），放在账号区第一项
        st.button(
            "个人中心",
            key="nav-profile",
            type="primary" if page == "个人中心" else "secondary",
            width="stretch",
            on_click=_goto,
            args=("个人中心",),
        )
        if st.button("退出登录", key="nav-logout", width="stretch"):
            sign_out()
            st.session_state.pop(GATE_PASS_KEY, None)  # 下次回来别带着上一个人的密码
            set_flash("已退出登录", "info")
            st.rerun()

        try:
            health = MatchApi(api_base_default, timeout=2.5).healthz()
            st.markdown(
                '<div class="atm-side-foot"><span class="atm-side-foot__dot"></span>'
                f'后端在线 v{health.get("version")}</div>',
                unsafe_allow_html=True,
            )
        except ApiError:
            st.markdown(
                '<div class="atm-side-foot"><span class="atm-side-foot__dot atm-side-foot__dot--off">'
                "</span>后端离线 · 去「评测与设置」检查</div>",
                unsafe_allow_html=True,
            )

    # 侧栏收起时的左边缘热区：CSS 里只在收起态启用
    st.markdown('<div class="atm-side-hot"></div>', unsafe_allow_html=True)


def _handle_expired() -> None:
    """token 过期/被吊销：清会话 → 留一条提示 → 回登录页。

    由 `api_client` 在「带 token 的请求拿到 401」时调用（包括缓存层的请求），
    所以页面里那些 `except ApiError: st.error(...)` 不用逐处改。
    """
    sign_out()
    set_flash("登录已过期，请重新登录", "warn")
    st.rerun()


# 缓存层（@st.cache_data）只拿得到 token 字符串，没法逐层传回调，这里注册一份全局的
set_unauthorized_handler(_handle_expired)


def _handle_api_error(exc: ApiError) -> None:
    """401 统一收拾：清会话 → 提示过期 → 回登录页；其它错误照常提示。"""
    if exc.status_code == 401:
        _handle_expired()
        return
    st.error(exc.user_text())


def main() -> None:
    st.set_page_config(
        page_title="AI 人才匹配｜岗位 · 人才库",
        page_icon="🎯",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    # 地址三层来源：环境变量 > Streamlit secrets（云端在 App settings 里贴）> 本机默认值
    config = WebConfig.from_env(_secrets_map())
    logged_in = bool(_token(config))
    inject_theme(extra_css=ACCOUNT_CSS + ("" if logged_in else GATE_CSS))

    # 路由守卫：没 token 只画登录/注册双 Tab，业务页一行都不渲染
    if not logged_in:
        _render_gate(config)
        return

    page = _resolve_page()
    if page == "账号管理" and not is_admin():
        page = "岗位管理"  # 非管理员即便手改 URL 也进不去
    st.session_state["page"] = page
    _sidebar(config.api_base_url, page, can_admin=is_admin())
    api = _api(config)

    if flash := pop_flash():
        with st.container():
            bg, fg, border = TONE_COLORS.get(flash["tone"], TONE_COLORS["info"])
            st.markdown(
                f'<div class="atm-gate__msg" style="background:{bg};color:{fg};border-color:{border}">'
                f"{html.escape(flash['text'])}</div>",
                unsafe_allow_html=True,
            )

    try:
        PAGES[page](api, config)
    except ApiError as exc:
        _handle_api_error(exc)
    except Exception as exc:  # noqa: BLE001 - 演示层兜底，避免整页白屏
        st.error(f"页面渲染异常：{exc}")
        st.caption("先确认后端 /healthz 可用；仍失败请查看启动终端里的 traceback。")

    # URL 与状态保持一致：既让侧栏链接/浏览器前后退有据可依，也避免两套状态打架
    if st.query_params.get("page") != page:
        st.query_params["page"] = page
    st.session_state["_page_seen"] = page


if __name__ == "__main__":
    main()
