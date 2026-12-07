"""P5 演示前端入口：`streamlit run app/web/app.py --server.port 8501`。

单页 + 侧边栏导航（不用 multipage 目录），所有业务动作都打 FastAPI 既有接口。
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
from app.web.config import WebConfig  # noqa: E402
from app.web.views import candidates, evaluation, home, jd, report, resume  # noqa: E402

PAGES = {
    "首页": home.render,
    "简历上传": resume.render,
    "JD 录入与召回": jd.render,
    "候选人列表": candidates.render,
    "报告与审批": report.render,
    "评测面板": evaluation.render,
}


def main() -> None:
    st.set_page_config(
        page_title="AI 人才匹配 · 演示",
        page_icon="🧭",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    config = WebConfig.from_env()

    with st.sidebar:
        st.title("🧭 人才匹配 Demo")
        st.caption("P5 演示层 · 只调用 FastAPI 既有接口")

        api_base = st.text_input("FastAPI 地址", value=st.session_state.get("api_base_url", config.api_base_url))
        st.session_state["api_base_url"] = api_base.rstrip("/")

        page = st.radio("页面", list(PAGES), key="page", label_visibility="collapsed")

        st.divider()
        try:
            health = MatchApi(st.session_state["api_base_url"], timeout=5).healthz()
            st.success(f"后端在线 · v{health.get('version')}")
            if health.get("mock_llm") or health.get("mock_embedding"):
                st.warning(
                    "当前是 Mock 模式："
                    + ("LLM " if health.get("mock_llm") else "")
                    + ("Embedding" if health.get("mock_embedding") else "")
                )
        except ApiError:
            st.error("后端离线")
            st.caption("先启动 uvicorn app.main:app --port 8080")

        with st.expander("当前演示上下文"):
            st.write(
                {
                    "job_id": st.session_state.get("job_id"),
                    "thread_id": st.session_state.get("thread_id"),
                    "report_id": st.session_state.get("report_id"),
                    "召回候选": len((st.session_state.get("recall") or {}).get("candidates") or []),
                }
            )
        if st.button("清空演示上下文"):
            for key in ["job_id", "parsed_job", "recall", "thread_id", "session", "report", "report_id", "last_ingest"]:
                st.session_state.pop(key, None)
            st.rerun()

        st.divider()
        st.caption("启动顺序：Qdrant → Ollama → FastAPI → Streamlit。详见 README《P5 演示》。")

    api = MatchApi(st.session_state["api_base_url"], config=config)
    try:
        PAGES[page](api, config)
    except ApiError as exc:
        st.error(exc.user_text())
    except Exception as exc:  # noqa: BLE001 - 演示层兜底，避免整页白屏
        st.error(f"页面渲染异常：{exc}")
        st.caption("先看后端是否健康；仍失败可查看终端日志（streamlit 控制台）。")


if __name__ == "__main__":
    main()
