"""P5-V2 演示前端入口：`streamlit run app/web/app.py --server.port 8502`（或 `.\\run_web.ps1`）。

信息结构（V2 蓝灰版）：
- 首页 = 岗位管理：岗位卡片列表，点「查看 JD 详情」进二级页，可返回；
- 人才库 = 通讯录：按岗位切 tab、左侧 A-Z 索引、人物卡片（LLM 评分 + 匹配度进度条）；
- 侧栏只留 5 个入口（岗位管理 / 人才库 / 简历入库 / 匹配中心 / 评测与设置），
  匹配中心内部再分「执行匹配 / 候选结果 / 报告审批」，避免八个入口挤在一起；
- 侧栏收起后留 10px 热区，鼠标移入自动展开，不会「收起来就回不来」。
"""

from __future__ import annotations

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

from app.web.api_client import ApiError, MatchApi  # noqa: E402
from app.web.components import inject_theme  # noqa: E402
from app.web.config import WebConfig  # noqa: E402
from app.web.views import (  # noqa: E402
    jobs,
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


# ---------- P7 登录 ----------
def _token(config: WebConfig) -> str:
    """会话里的 token 优先；其次环境变量 ATM_API_TOKEN（无界面部署用）。"""
    return str(st.session_state.get("api_token") or config.api_token or "").strip()


def _render_login(config: WebConfig) -> bool:
    """没登录就只画登录卡片，业务页一行都不渲染。返回是否已登录。"""
    if _token(config):
        return True

    st.markdown(
        '<div class="atm-brand atm-brand--gate">'
        '<div><span class="atm-brand__mark">AI</span>'
        '<span class="atm-brand__name">人才匹配</span></div>'
        '<div class="atm-brand__sub">简历 · JD · 可解释匹配</div>'
        "</div>",
        unsafe_allow_html=True,
    )
    left, mid, right = st.columns([1, 1.1, 1])
    with mid:
        st.markdown("#### 登录")
        st.caption("账号由管理员发邀请码注册；首次部署的默认管理员是 admin / ***REMOVED***。")
        with st.form("login-form", clear_on_submit=False):
            username = st.text_input("账号", value="admin", autocomplete="username")
            password = st.text_input("密码", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("登录", type="primary", width="stretch")
        if submitted:
            api = MatchApi(config.api_base_url, config=config)
            try:
                with st.status("正在登录…", expanded=False) as status:
                    body = api.login(username.strip(), password)
                    me = body.get("user") or api.me().get("user") or {}
                    st.write(f"已登录：{me.get('username')}（{me.get('role')}）")
                    status.update(label="登录成功", state="complete")
            except ApiError as exc:
                st.error(exc.user_text())
            else:
                st.session_state["api_token"] = api.token
                st.session_state["api_user"] = me
                st.session_state["api_base_url"] = config.api_base_url
                from app.web.cache import invalidate as invalidate_cache

                invalidate_cache()  # 换人换权限，旧缓存一律作废
                st.rerun()
    return False


def _sidebar(api_base_default: str, page: str) -> None:
    with st.sidebar:
        st.markdown(
            '<div class="atm-brand">'
            '<div><span class="atm-brand__mark">AI</span>'
            '<span class="atm-brand__name">人才匹配</span></div>'
            '<div class="atm-brand__sub">简历 · JD · 可解释匹配</div>'
            "</div>",
            unsafe_allow_html=True,
        )
        if user := st.session_state.get("api_user"):
            st.caption(f"当前账号：{user.get('username')}（{user.get('role')}）")
            if st.button("退出登录", key="nav-logout", width="stretch"):
                st.session_state.pop("api_token", None)
                st.session_state.pop("api_user", None)
                from app.web.cache import invalidate as invalidate_cache

                invalidate_cache()
                st.rerun()
        for name, key in NAV_ITEMS:
            st.button(
                name,
                key=key,
                type="primary" if name == page else "secondary",
                width="stretch",
                on_click=_goto,
                args=(name,),
            )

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


def main() -> None:
    st.set_page_config(
        page_title="AI 人才匹配｜岗位 · 人才库",
        page_icon="🎯",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_theme()
    # 地址三层来源：环境变量 > Streamlit secrets（云端在 App settings 里贴）> 本机默认值
    config = WebConfig.from_env(_secrets_map())

    # P7：没 token 就只画登录页（业务页完全不渲染，也就不会打出 401 的错）
    if not _render_login(config):
        return

    page = _resolve_page()
    st.session_state["page"] = page
    _sidebar(config.api_base_url, page)
    api = MatchApi(
        st.session_state.get("api_base_url", config.api_base_url),
        config=config,
        token=_token(config),
    )

    try:
        PAGES[page](api, config)
    except ApiError as exc:
        st.error(exc.user_text())
    except Exception as exc:  # noqa: BLE001 - 演示层兜底，避免整页白屏
        st.error(f"页面渲染异常：{exc}")
        st.caption("先确认后端 /healthz 可用；仍失败请查看启动终端里的 traceback。")

    # URL 与状态保持一致：既让侧栏链接/浏览器前后退有据可依，也避免两套状态打架
    if st.query_params.get("page") != page:
        st.query_params["page"] = page
    st.session_state["_page_seen"] = page


if __name__ == "__main__":
    main()
