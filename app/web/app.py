"""P5/P6 演示前端入口：`streamlit run app/web/app.py --server.port 8502`（或 `.\\run_web.ps1`）。

信息结构（P6.6 改造）：
- 首页 = 岗位管理（岗位列表 → 岗位 JD 二级页）；
- 人才库 = 按姓名首字母排序的人才表，点进去看 LLM 评价 / 人工备注 / 简历原件；
- 技术栈与 LLM 配置从首页挪到最后（设置页）；
- 侧栏收起后留热区，鼠标移入自动展开，不会「收起来就回不来」。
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
    candidates,
    evaluation,
    jobs,
    report,
    resume,
    settings,
    talent,
    jd,
)

PAGES = {
    "岗位管理": jobs.render,
    "人才库": talent.render,
    "简历入库": resume.render,
    "智能匹配": jd.render,
    "匹配结果": candidates.render,
    "报告与审批": report.render,
    "评测": evaluation.render,
    "设置": settings.render,
}

# 旧会话里可能残留老页面名，做个别名，避免 KeyError
_ALIASES = {
    "首页": "岗位管理",
    "首页介绍": "岗位管理",
    "JD 录入与召回": "智能匹配",
    "JD 录入 & 人才库检索": "智能匹配",
    "候选人列表": "匹配结果",
    "候选结果列表": "匹配结果",
    "报告与审批": "报告与审批",
    "匹配报告与人工审批": "报告与审批",
    "评测面板": "评测",
}


def _sidebar(api_base_default: str) -> tuple[str, str]:
    with st.sidebar:
        st.markdown(
            '<div class="atm-brand">'
            '<div><span class="atm-brand__mark">AI</span>'
            '<span class="atm-brand__name">人才匹配</span></div>'
            '<div class="atm-brand__sub">简历 · JD · 可解释匹配</div>'
            "</div>",
            unsafe_allow_html=True,
        )

        page = st.session_state.get("page", "岗位管理")
        page = _ALIASES.get(page, page)
        if page not in PAGES:
            page = "岗位管理"
        page = st.radio("导航", list(PAGES), index=list(PAGES).index(page), label_visibility="collapsed")
        st.session_state["page"] = page

        try:
            health = MatchApi(api_base_default, timeout=2.5).healthz()
            st.markdown(
                f'<div class="atm-side-status"><span class="atm-side-status__dot"></span>'
                f'后端在线 · v{health.get("version")}</div>',
                unsafe_allow_html=True,
            )
        except ApiError:
            st.markdown(
                '<div class="atm-side-status"><span class="atm-side-status__dot atm-side-status__dot--off">'
                "</span>后端离线 · 去「设置」检查</div>",
                unsafe_allow_html=True,
            )

    # 侧栏收起时的左边缘热区：CSS 里只在 aria-expanded=false 时启用
    st.markdown('<div class="atm-side-hot"></div>', unsafe_allow_html=True)
    return page, st.session_state.get("api_base_url", api_base_default)


def main() -> None:
    st.set_page_config(
        page_title="AI 人才匹配｜岗位 · 人才库",
        page_icon="🎯",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_theme()
    config = WebConfig.from_env()

    page, api_base = _sidebar(config.api_base_url)
    api = MatchApi(api_base, config=config)

    try:
        PAGES[page](api, config)
    except ApiError as exc:
        st.error(exc.user_text())
    except Exception as exc:  # noqa: BLE001 - 演示层兜底，避免整页白屏
        st.error(f"页面渲染异常：{exc}")
        st.caption("先确认后端 /healthz 可用；仍失败请查看启动终端里的 traceback。")


if __name__ == "__main__":
    main()
