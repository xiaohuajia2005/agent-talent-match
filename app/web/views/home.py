"""首页：项目定位 + 链路状态自检（技术细节收进折叠块，访客先看价值）。"""

from __future__ import annotations

import time

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import health as cached_health
from app.web.cache import invalidate_probes
from app.web.cache import ollama as cached_ollama
from app.web.cache import qdrant as cached_qdrant
from app.web.components import chips, page, section, status_card
from app.web.config import WebConfig
from app.web.display import safe_json
from app.web.progress import flash, run_with_status, show_flash, stage


def _collection_summary(summary: dict) -> str:
    """集合 → 人话：简历份数 / 原文片段 / 岗位数。"""
    collections = summary.get("collections") or {}
    parts = []
    labels = {
        "candidates_v1": "简历",
        "chunks_v1": "原文片段",
        "jobs_v1": "岗位",
    }
    for name, label in labels.items():
        if name in collections:
            value = collections.get(name)
            parts.append(f"{label} {value if value is not None else '?'}")
    if not parts:
        return "已连接，暂无集合"
    return " · ".join(parts)


def render(api: MatchApi, config: WebConfig) -> None:
    page(
        "AI 人才匹配 Agent｜简历-JD 可解释匹配",
        "基于 FastAPI + Qdrant 多路向量召回 + RRF 融合 + LangGraph 精判 + HITL 人工审批，"
        "输出带证据溯源的加权匹配报告。",
        "Talent Match Agent · Demo",
        step=None,
        done=(),
        meta=[
            ("4 路命名向量召回", "info"),
            ("RRF 融合", "info"),
            ("LangGraph 状态机", "idle"),
            ("逐条证据回查", "ok"),
            ("人工审批闸门", "warn"),
        ],
        compact=False,
    )

    st.markdown(
        '<div class="atm-line" style="margin:14px 0 4px">'
        "简历与 JD 先被结构化，再从四个语义维度分别检索、按 RRF 融合排序；"
        "LLM 逐条判断岗位要求是否被原文证据支撑，人工审批后才生成可复算的加权得分。"
        "</div>",
        unsafe_allow_html=True,
    )

    # ---------------- 链路状态 ----------------
    section("链路状态", "四个依赖服务的实时连通性；全部绿色即可完整走一遍演示。")
    if st.button("重新检测", type="primary", width="content"):
        for key in ("embed_probe", "llm_probe"):
            st.session_state.pop(key, None)
        invalidate_probes()  # 只让探针重新发请求，不动其他缓存
        st.rerun()

    show_flash("home")

    health: dict | None = None
    c1, c2, c3, c4 = st.columns(4)

    with c1:
        try:
            health = cached_health(api.base_url, token=api.token)
            status_card(
                "FastAPI",
                "业务接口服务",
                True,
                [f"v{health.get('version')} · 已连接"],
            )
        except ApiError:
            status_card("FastAPI", "业务接口服务", False, ["连不上后端 · 先启动 uvicorn"])

    with c2:
        try:
            summary = cached_qdrant(api.base_url, token=api.token)
            status_card("Qdrant", "向量库，存放简历、岗位片段", True, [_collection_summary(summary)])
        except ApiError:
            status_card("Qdrant", "向量库，存放简历、岗位片段", False, ["向量库不可用"])

    with c3:
        probe = st.session_state.get("embed_probe")
        try:
            ollama_payload = cached_ollama(api.base_url, token=api.token)
            installed = bool(ollama_payload.get("installed"))
            lines = ["bge-m3 已就绪" if installed else "bge-m3 未找到"]
            if probe:
                lines.append(f"自检通过 · {probe.get('dims')} 维 / {probe.get('elapsed')}s")
            status_card("Ollama", "向量化模型（bge-m3）", installed, lines)
        except ApiError:
            status_card("Ollama", "向量化模型（bge-m3）", False, ["Embedding 服务不可用"])

    with c4:
        llm_probe = st.session_state.get("llm_probe")
        if health is None:
            status_card("LLM", "岗位要求判定、证据抽取", None, ["随 FastAPI 一起检测"])
        elif health.get("mock_llm"):
            status_card("LLM", "岗位要求判定、证据抽取", False, ["当前为 Mock 模式", "演示真实精判请置 MOCK_LLM=false"])
        else:
            lines = ["真实后端已配置"]
            if llm_probe:
                lines.append(f"自检通过 · {llm_probe.get('elapsed')}s / {llm_probe.get('requirements')} 条要求")
            status_card("LLM", "岗位要求判定、证据抽取", True if llm_probe else None, lines)

    # ---------------- 自检动作 ----------------
    b1, b2 = st.columns(2)
    with b1:
        if st.button("Embedding 自检", width="content"):
            with st.status("Embedding 自检", expanded=True) as box:
                stage(box, "① Ollama /v1/embeddings 最小请求")
                try:
                    probe_payload = run_with_status(
                        box, api.embedding_probe, label="② 正在调用 bge-m3（首次加载约 10s）"
                    )
                    st.session_state["embed_probe"] = probe_payload
                    stage(box, f"③ 维度 {probe_payload.get('dims')} / 耗时 {probe_payload.get('elapsed')}s", done=True)
                    box.update(label="Embedding 可用（1024 维）", state="complete", expanded=False)
                    flash("home", "Embedding 自检通过")
                except ApiError as exc:
                    box.update(label="Embedding 自检失败", state="error", expanded=True)
                    st.error(exc.user_text())
            st.rerun()
    with b2:
        if st.button("LLM 自检", width="content"):
            demo_text = (
                "公司：合肥演示科技有限公司\n"
                "岗位：Python 后端工程师\n"
                "要求：3 年以上 Python 经验，熟悉 FastAPI 与向量检索。\n"
                "地点：合肥"
            )
            with st.status("LLM 自检", expanded=True) as box:
                stage(box, "① 提交一段极短 JD 给真实 LLM")
                started = time.perf_counter()
                try:
                    parsed = run_with_status(
                        box,
                        lambda: api.parse_job(demo_text, job_id="job-web-probe"),
                        label="② 正在请求 LLM 解析",
                    )
                    job = parsed.get("job") or {}
                    st.session_state["llm_probe"] = {
                        "elapsed": round(time.perf_counter() - started, 2),
                        "requirements": len(job.get("requirements") or []),
                    }
                    stage(box, f"③ 解析出 {len(job.get('requirements') or [])} 条要求", done=True)
                    box.update(label="LLM 可用", state="complete", expanded=False)
                    flash("home", "LLM 自检通过")
                except ApiError as exc:
                    box.update(label="LLM 自检失败", state="error", expanded=True)
                    st.error(exc.user_text())
            st.rerun()

    st.markdown(
        '<div class="atm-hint">Embedding 自检会真跑一次 bge-m3（首次加载约 10s）；'
        "LLM 自检会消耗一次极小的解析请求。</div>",
        unsafe_allow_html=True,
    )

    # ---------------- 下一步 ----------------
    st.divider()
    left, right = st.columns([3, 2])
    with left:
        st.markdown("**建议的演示动线**")
        st.markdown(
            "1. 上传一份简历 → 写入人才库\n"
            "2. 录入 JD → 检索人才库 → 多路召回\n"
            "3. 逐条精判 → 查看可解释报告 → 人工审批\n"
            "4. 评测面板查看 Recall / Precision / F1"
        )
    with right:
        if st.button("开始演示：上传简历 →", type="primary", width="stretch"):
            st.session_state["page"] = "简历上传"
            st.rerun()

    # ---------------- 技术细节 ----------------
    with st.expander("项目说明（架构 / 打分口径 / 启动顺序）", expanded=False):
        st.markdown(
            """
**数据流**：简历 PDF → 解析结构体 + 分块 → 4 路命名向量写入 `candidates_v1` / `chunks_v1`；
JD → 结构化（requirements + 硬过滤）→ 召回（Qdrant Filter 下推 + RRF）→ LangGraph 逐条精判 →
`human_review` 闸门 → approve 后按 `weighted_average_v1` 落 `match_reports`。

**打分口径**：`weighted_average_v1`，MET=1.0 / PARTIALLY_MET=0.5 / UNMET=0，UNKNOWN 不进分母，
总分 = Σ(权重×分值)/Σ权重；每条 MET 必须带原文引用且通过回查（`exact-match-v1`）。

**启动顺序**：`ollama serve` → `qdrant.exe` → `uvicorn app.main:app --port 8080` → `\\run_web.ps1`。
            """
        )
        st.caption("健康检查原始响应")
        st.code(safe_json(health or {"status": "unavailable"}, 1200), language="json")
