"""首页：项目简介 + 三链路状态卡片（只读探针，不消耗 LLM token）。"""

from __future__ import annotations

import time

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig
from app.web.display import safe_json


def _card(title: str, ok: bool | None, body: list[str]) -> None:
    icon = "🟢" if ok else ("🔴" if ok is False else "⚪")
    st.markdown(f"**{icon} {title}**")
    for line in body:
        st.caption(line)


def render(api: MatchApi, config: WebConfig) -> None:
    st.title("🧭 AI 人才匹配 · 演示")
    st.caption("FastAPI + Qdrant 多路召回 + LangGraph 精判 + HITL 人工审批 + 可解释 MatchReport")

    st.markdown(
        """
**这条链路做什么**：把简历和 JD 都变成结构化对象 → 四路命名向量召回并用 RRF 融合 →
LLM 逐条判定岗位要求是否被证据支撑 → 人工审批闸门 → 落一份可解释的匹配报告。

**演示关注点**：召回可解释（每路相似度与排名都保留）、判定可追溯（每条 MET 都必须有原文引用且通过回查）、
分数可复算（`weighted_average_v1`，UNKNOWN 不进分母）。
        """
    )

    st.subheader("链路状态自检")
    if st.button("重新检测", type="primary"):
        st.session_state.pop("health_probe", None)
        st.session_state.pop("worker_probe", None)

    col_api, col_qdrant, col_ollama, col_llm = st.columns(4)

    # --- FastAPI ---
    health: dict | None = None
    with col_api:
        try:
            health = api.healthz()
            _card(
                "FastAPI",
                True,
                [f"{health.get('app')} v{health.get('version')}", f"暴露接口：{config.api_base_url}"],
            )
        except ApiError as exc:
            _card("FastAPI", False, ["连不上后端", exc.hint or str(exc)])

    # --- Qdrant ---
    with col_qdrant:
        try:
            summary = api.qdrant_summary()
            collections = summary.get("collections") or {}
            body = [f"{name}：{points if points is not None else '?'} points" for name, points in collections.items()]
            _card("Qdrant", True, body or ["已连接，但还没有集合"])
        except ApiError as exc:
            _card("Qdrant", False, ["向量库不可用", exc.hint or str(exc)])

    # --- Ollama / Embedding ---
    with col_ollama:
        probe = st.session_state.get("embed_probe")
        try:
            status = api.ollama_status()
            body = [f"{config.embedding_model}：{'已安装' if status.get('installed') else '未找到'}"]
            if status.get("models"):
                body.append("模型：" + "、".join(status["models"][:4]))
            if probe:
                body.append(f"自检：{probe.get('dims')} 维 / {probe.get('elapsed')}s")
            _card("Ollama（bge-m3）", status.get("installed"), body)
        except ApiError as exc:
            _card("Ollama（bge-m3）", False, ["Embedding 服务不可用", exc.hint or str(exc)])

    # --- LLM ---
    with col_llm:
        mock_llm = (health or {}).get("mock_llm")
        if health is None:
            _card("LLM 后端", None, ["随 FastAPI 一起检测"])
        elif mock_llm:
            _card("LLM 后端", False, ["当前是 MockLLM（MOCK_LLM=true）", "演示真实精判请置 MOCK_LLM=false"])
        else:
            probe = st.session_state.get("llm_probe")
            body = ["真实后端（降级链：llm-env → qwen3-flash → seed-2.0-lite → deepseek-flash）"]
            body.append(
                f"最近一次解析：{probe.get('elapsed')}s / {probe.get('requirements')} 条要求"
                if probe
                else "未探测（避免消耗 token）"
            )
            _card("LLM 后端", None if probe is None else True, body)

    st.divider()
    left, right = st.columns([1, 1])
    with left:
        st.markdown("**Embedding 自检（会真跑一次 bge-m3）**")
        st.caption("调用 Ollama 的 `/v1/embeddings`，确认维度为 1024。首次加载模型可能 10s 以上。")
        if st.button("跑一次 embedding 自检"):
            with st.spinner("调用 bge-m3 …"):
                try:
                    st.session_state["embed_probe"] = api.embedding_probe()
                    st.success(f"通过：{st.session_state['embed_probe']}")
                except ApiError as exc:
                    st.error(exc.user_text())
    with right:
        st.markdown("**LLM 自检（会消耗一次极小请求）**")
        st.caption("用一段 3 行 JD 走 `/jobs/parse`，验证 Key、网络与 JSON 输出。")
        if st.button("跑一次 LLM 自检"):
            demo_text = (
                "公司：合肥演示科技有限公司\n"
                "岗位：Python 后端工程师\n"
                "要求：3 年以上 Python 经验，熟悉 FastAPI 与向量检索。\n"
                "地点：合肥"
            )
            with st.spinner("调用真实 LLM 解析 JD …"):
                started = time.perf_counter()
                try:
                    parsed = api.parse_job(demo_text, job_id="job-web-probe")
                    job = parsed.get("job") or {}
                    st.session_state["llm_probe"] = {
                        "elapsed": round(time.perf_counter() - started, 2),
                        "requirements": len(job.get("requirements") or []),
                        "title": (job.get("basic") or {}).get("title"),
                    }
                    st.success(
                        f"通过：{st.session_state['llm_probe']['elapsed']}s，"
                        f"{st.session_state['llm_probe']['requirements']} 条要求"
                    )
                except ApiError as exc:
                    st.error(exc.user_text())

    with st.expander("原始健康检查响应"):
        st.code(safe_json(health or {"status": "unavailable"}), language="json")

    st.divider()
    st.markdown(
        """
**演示启动顺序**（详见 README「P5 演示」）：

1. `qdrant.exe`（本机 6333）
2. `ollama serve`（本机 11434，已 pull bge-m3）
3. `uvicorn app.main:app --port 8080`（真实模式：`MOCK_LLM=false`、`MOCK_EMBEDDING=false`）
4. `.\run_web.ps1`（等价于 `streamlit run app/web/app.py --server.port 8502`）
        """
    )
