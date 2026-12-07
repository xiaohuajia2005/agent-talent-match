"""JD 录入页：JD 文本 → `/jobs/parse` → `/jobs/ingest` → `/match/recall` → `/match/analyze`。"""

from __future__ import annotations

import uuid

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig
from app.web.display import recall_filter_line, recall_rows, safe_json, short

DEMO_JD = """公司：杭州知衡数据科技有限公司
岗位：高级后端工程师（AI 应用方向）
地点：杭州（可接受上海、合肥）
薪资：25-40K·14 薪
岗位职责：
1. 负责招聘与搜索类产品的后端服务设计与开发，独立负责服务端模块从设计到上线；
2. 维护 Qdrant 多路命名向量召回链路，落地 RRF 融合策略；
3. 对接 LLM 结构化输出与证据链校验，保证判定结果可追溯。
任职要求：
1. 3 年以上 Python 后端开发经验，熟悉 FastAPI；
2. 熟悉向量数据库（Qdrant / Milvus 等），理解多路召回与融合策略；
3. 有 LLM 应用落地经验，理解结构化输出与提示词工程；
4. 本科及以上，计算机相关专业；
5. 有良好的跨团队沟通与文档沉淀习惯。"""


def _requirements_rows(job: dict) -> list[dict]:
    rows = []
    for req in job.get("requirements") or []:
        rows.append(
            {
                "要求 ID": req.get("requirement_id"),
                "类型": "必备" if req.get("type") == "MUST_HAVE" else "加分",
                "类别": req.get("category"),
                "权重": req.get("weight"),
                "原文": short(req.get("text"), 110),
            }
        )
    return rows


def render(api: MatchApi, config: WebConfig) -> None:
    st.title("🧾 JD 录入与召回")
    st.caption("先用真实 LLM 把 JD 结构化，再入库；召回与精判都复用同一份结构化 job，避免重复解析。")

    col_main, col_side = st.columns([2, 1])
    with col_side:
        job_id_input = st.text_input("岗位 ID（可选）", value=st.session_state.get("job_id", ""))
        limit = st.slider("召回条数上限", min_value=1, max_value=20, value=10)
        eval_top_n = st.slider("本次精判候选人数", min_value=1, max_value=5, value=3)
        st.caption("真实 LLM 逐条判定，候选人多会明显变慢（每个候选人 5–15s）。")
    with col_main:
        job_text = st.text_area("岗位描述（JD 原文）", value=st.session_state.get("jd_text", DEMO_JD), height=260)
        st.session_state["jd_text"] = job_text

    if not job_text.strip():
        st.warning("先填 JD 文本。")
        return

    c1, c2, c3 = st.columns(3)
    parse_clicked = c1.button("① 解析 JD", type="primary")
    ingest_clicked = c2.button("② 解析并入库")
    recall_clicked = c3.button("③ 召回候选")

    job = st.session_state.get("parsed_job")

    if parse_clicked or ingest_clicked:
        resolved_id = job_id_input.strip() or f"job-web-{uuid.uuid4().hex[:8]}"
        with st.spinner("真实 LLM 解析 JD（约 10–40s）…"):
            try:
                parsed = api.parse_job(job_text, job_id=resolved_id)
                job = parsed.get("job") or {}
                st.session_state["parsed_job"] = job
                st.session_state["job_id"] = job.get("job_id") or resolved_id
                st.session_state.pop("recall", None)
                st.success(f"解析成功：{st.session_state['job_id']}")
            except ApiError as exc:
                st.error(exc.user_text())
                job = None

        if ingest_clicked and job:
            with st.spinner("写入 jobs_v1 / chunks_v1 …"):
                try:
                    result = api.ingest_job(job)
                    st.session_state["job_ingest"] = result
                    st.success(
                        f"入库成功：{result.get('job_id')}（{result.get('points_indexed')} 个点、"
                        f"{result.get('chunks_indexed')} 个原文块）"
                    )
                except ApiError as exc:
                    st.error(exc.user_text())

    job = st.session_state.get("parsed_job")
    if job:
        st.subheader("结构化 Job")
        basic = job.get("basic") or {}
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("岗位", short(basic.get("title"), 16) or "—")
        col2.metric("公司", short(basic.get("company"), 12) or "—")
        col3.metric("城市", basic.get("city") or "—")
        col4.metric("要求条数", len(job.get("requirements") or []))

        st.dataframe(_requirements_rows(job), hide_index=True)
        st.caption("硬过滤（下推到 Qdrant Filter）：" + safe_json(job.get("hard_filters") or {}, 300).replace("\n", " "))

        with st.expander("完整 job JSON"):
            st.code(safe_json(job), language="json")

    if recall_clicked:
        job = st.session_state.get("parsed_job")
        if not job:
            st.warning("先点「① 解析 JD」，召回需要结构化岗位。")
        else:
            with st.spinner("多路召回 + RRF 融合 …"):
                try:
                    recall = api.recall(job=job, job_id=st.session_state.get("job_id"), limit=limit)
                    st.session_state["recall"] = recall
                    st.session_state.pop("thread_id", None)
                    st.session_state.pop("report_id", None)
                except ApiError as exc:
                    st.error(exc.user_text())

    recall = st.session_state.get("recall")
    if recall:
        st.divider()
        st.subheader("召回结果")
        stats = recall.get("stats") or {}
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("召回候选", stats.get("returned", len(recall.get("candidates") or [])))
        col2.metric("融合前候选", stats.get("candidates_fused"))
        col3.metric("附带原文块", stats.get("chunks_attached"))
        col4.metric("命中通道", "、".join((stats.get("per_vector_hits") or {}).keys()) or "—")
        st.caption("硬过滤：" + recall_filter_line(recall))

        rows = recall_rows(recall)
        if rows:
            st.dataframe(rows, hide_index=True)
            with st.expander("每个候选人的原文片段（chunk 引用）"):
                for item in recall.get("candidates") or []:
                    st.markdown(f"**#{item.get('rank')} {item.get('candidate_id')}**")
                    for chunk in item.get("chunks") or []:
                        st.caption(
                            f"`{chunk.get('chunk_id')}` [{chunk.get('start_offset')}–{chunk.get('end_offset')}] "
                            f"score={chunk.get('score'):.3f}"
                        )
                        st.code(short(chunk.get("quote"), 500), language=None)
        else:
            st.info("召回为空：确认简历已入库、硬过滤（城市/年限/必备技能）不是过严。")

        st.divider()
        st.markdown("**下一步：让 LLM 逐条判定，再进人工审批闸门。**")
        if st.button("④ 召回 + 精判（真实 LLM）", type="primary"):
            with st.spinner("精判中：召回 → 逐条判定 → 证据回查 …"):
                try:
                    session_payload = api.analyze(
                        st.session_state["job_id"],
                        job=st.session_state["parsed_job"],
                        limit=limit,
                        eval_top_n=eval_top_n,
                    )
                    st.session_state["thread_id"] = session_payload.get("thread_id")
                    st.session_state["session"] = session_payload
                    st.session_state["page"] = "报告与审批"
                except ApiError as exc:
                    st.error(exc.user_text())
                    st.stop()
            st.success(f"会话已生成：{st.session_state['thread_id']}（等待人工审批）")
            st.rerun()

    st.caption(f"API {config.api_base_url}")
