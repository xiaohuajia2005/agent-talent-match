"""P5 演示前端入口：`streamlit run app/web/app.py --server.port 8502`（或 `.\run_web.ps1`）。

单页 + 侧边栏导航；所有业务动作都打 FastAPI 既有接口，展示逻辑在 app/web/views/。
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
from app.web.views import candidates, evaluation, home, jd, report, resume  # noqa: E402

PAGES = {
    "首页介绍": home.render,
    "简历上传": resume.render,
    "JD 录入 & 人才库检索": jd.render,
    "候选结果列表": candidates.render,
    "匹配报告与人工审批": report.render,
    "评测面板": evaluation.render,
}

# 旧会话里可能残留老页面名，做个别名，避免 KeyError
_ALIASES = {
    "首页": "首页介绍",
    "JD 录入与召回": "JD 录入 & 人才库检索",
    "候选人列表": "候选结果列表",
    "报告与审批": "匹配报告与人工审批",
}


def _sidebar(api_base_default: str) -> tuple[str, str]:
    with st.sidebar:
        st.markdown(
            '<div style="font-family:\'Noto Serif SC\',\'Songti SC\',serif;font-weight:700;'
            'font-size:1.06rem;color:#0B3D91;letter-spacing:.01em">AI 人才匹配 Agent</div>'
            '<div style="color:#6B7280;font-size:.76rem;margin:4px 0 4px;letter-spacing:.06em">'
            "RESUME · JD · EXPLAINABLE MATCH</div>"
            '<div style="height:2px;width:36px;background:#C8102E;border-radius:2px;margin:0 0 18px"></div>',
            unsafe_allow_html=True,
        )

        page = st.session_state.get("page", "首页介绍")
        page = _ALIASES.get(page, page)
        if page not in PAGES:
            page = "首页介绍"
        page = st.radio("导航", list(PAGES), index=list(PAGES).index(page), label_visibility="collapsed")
        st.session_state["page"] = page

        st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
        try:
            health = MatchApi(api_base_default, timeout=3).healthz()
            st.markdown(
                f'<div class="atm-hint">🟢 后端在线 · v{health.get("version")}</div>',
                unsafe_allow_html=True,
            )
        except ApiError:
            st.markdown('<div class="atm-hint">🔴 后端离线</div>', unsafe_allow_html=True)

        with st.expander("连接设置", expanded=False):
            api_base = st.text_input(
                "FastAPI 地址",
                value=st.session_state.get("api_base_url", api_base_default),
                label_visibility="collapsed",
            )
            st.session_state["api_base_url"] = api_base.rstrip("/") or api_base_default
            if st.button("恢复默认地址", width="stretch"):
                st.session_state.pop("api_base_url", None)
                st.rerun()

        with st.expander("当前演示上下文", expanded=False):
            ctx = {
                "岗位": st.session_state.get("job_id"),
                "会话": st.session_state.get("thread_id"),
                "报告": st.session_state.get("report_id"),
                "召回候选": len((st.session_state.get("recall") or {}).get("candidates") or []),
            }
            for key, value in ctx.items():
                st.markdown(
                    f'<div class="atm-hint">{key}：{value or "—"}</div>', unsafe_allow_html=True
                )
            if st.button("清空上下文", width="stretch"):
                for key in [
                    "job_id",
                    "parsed_job",
                    "recall",
                    "thread_id",
                    "session",
                    "report",
                    "report_id",
                    "last_ingest",
                ]:
                    st.session_state.pop(key, None)
                st.rerun()

        st.markdown(
            '<div class="atm-hint" style="margin-top:14px">启动顺序：Ollama → Qdrant → FastAPI → 前端</div>',
            unsafe_allow_html=True,
        )
    return page, st.session_state["api_base_url"]


def main() -> None:
    st.set_page_config(
        page_title="AI 人才匹配 Agent｜简历-JD 可解释匹配",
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
        st.caption("先确认后端 /v1 健康检查可用；仍失败请查看启动终端里的 traceback。")


if __name__ == "__main__":
    main()
