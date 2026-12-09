"""JD 录入 & 人才库检索页：人才库存量总览 → JD 结构化 → 多路召回（→ 精判）。"""

from __future__ import annotations

import uuid

import pandas as pd
import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import invalidate as invalidate_cache
from app.web.components import chips_html, empty_state, kpis, page_head, section
from app.web.config import WebConfig
from app.web.display import recall_filter_line, safe_json, short
from app.web.library import (
    TalentLibrary,
    TalentLibraryError,
    aggregate_profiles,
    filter_profiles,
    profile_rows,
)
from app.web.progress import run_with_status, stage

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


@st.cache_data(ttl=20, show_spinner=False)
def _load_profiles(qdrant_url: str, collection: str):
    """人才库只读快照，20s 缓存；上传新简历后可点「刷新」清缓存。"""
    library = TalentLibrary(config=WebConfig(qdrant_url=qdrant_url), collection=collection)
    return library.profiles()


def _requirements_rows(job: dict) -> list[dict]:
    return [
        {
            "要求 ID": req.get("requirement_id"),
            "类型": "必备" if req.get("type") == "MUST_HAVE" else "加分",
            "权重": req.get("weight"),
            "原文": short(req.get("text"), 100),
        }
        for req in job.get("requirements") or []
    ]


def _render_pool(profiles, aggregate) -> None:
    """人才库概览：总量、标签分布、可筛选的脱敏列表。"""
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("存量简历", aggregate["total"])
    c2.metric("平均工作年限", "—" if aggregate["avg_years"] is None else f"{aggregate['avg_years']} 年")
    c3.metric("城市覆盖", len(aggregate["cities"]))
    c4.metric("技能标签", len(aggregate["skills"]))

    if not profiles:
        st.info("人才库还是空的：先到「简历上传」上传一份 PDF。")
        return

    chart_left, chart_right = st.columns(2)
    with chart_left:
        st.caption("技能标签分布（Top 8）")
        top_skills = dict(list(aggregate["skills"].items())[:8])
        st.bar_chart(
            pd.DataFrame({"简历数": list(top_skills.values())}, index=list(top_skills)),
            height=180,
            width="stretch",
        )
    with chart_right:
        st.caption("城市分布")
        cities_chart = aggregate["cities"]
        st.bar_chart(
            pd.DataFrame({"简历数": list(cities_chart.values())}, index=list(cities_chart)),
            height=180,
            width="stretch",
        )

    st.markdown(
        '<div class="atm-hint" style="margin:6px 0 2px">工作年限分布</div>'
        + chips_html([(f"{bucket} · {count}", "idle") for bucket, count in aggregate["years_buckets"].items()]),
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        r1c1, r1c2 = st.columns(2)
        cities = r1c1.multiselect("城市", sorted(aggregate["cities"]), placeholder="全部城市")
        skill_options = list(aggregate["skills"])[:24]
        skills = r1c2.multiselect("技能标签", skill_options, placeholder="全部技能")

        r2c1, r2c2 = st.columns(2)
        min_years = r2c1.number_input("最低年限", min_value=0, max_value=20, value=0, step=1)
        keyword = r2c2.text_input("关键词", placeholder="岗位意向 / 技能 / 编号")

        filtered = filter_profiles(
            profiles,
            cities=cities,
            skills=skills,
            min_years=min_years if min_years > 0 else None,
            keyword=keyword,
        )
        st.caption(f"命中 {len(filtered)} / {aggregate['total']} 份简历（已脱敏：不展示姓名与完整 ID）")
        st.dataframe(profile_rows(filtered), hide_index=True, width="stretch")

    with st.expander("人才库数据说明", expanded=False):
        st.markdown(
            "后端契约没有「列出人才库」接口，这里由前端**只读 scroll** `candidates_v1` 聚合而成："
            "不写库、不改 schema、不动集合结构；Qdrant 不可用时该面板降级为提示，不影响上传与召回。"
        )


def render(api: MatchApi, config: WebConfig) -> None:
    page_head("智能匹配", "输入 JD → 解析 → 检索；岗位与人才分别在左侧「岗位管理」「人才库」。")

    # 人才库存量只留四个指标，明细图表统一收在「人才库」页
    try:
        profiles = _load_profiles(config.qdrant_url, "candidates_v1")
        aggregate = aggregate_profiles(profiles)
        kpis(
            [
                (aggregate["total"], "在库简历"),
                (aggregate["avg_years"] if aggregate["avg_years"] is not None else "—", "平均年限"),
                (len(aggregate["cities"]), "覆盖城市"),
                (len(aggregate["skills"]), "技能标签"),
            ]
        )
    except TalentLibraryError as exc:
        st.warning(f"{exc}；人才库指标暂不可用，可直接录入 JD 并召回。")
    except Exception as exc:  # noqa: BLE001 - 只读视图，任何异常都不该挡住主链路
        st.warning(f"人才库读取失败：{exc}")

    # ---------------- JD 录入 ----------------
    section("录入岗位描述")

    job_text = st.text_area(
        "岗位描述（JD 原文）",
        value=st.session_state.get("jd_text", DEMO_JD),
        height=240,
        label_visibility="collapsed",
    )
    st.session_state["jd_text"] = job_text

    with st.expander("检索参数", expanded=False):
        p1, p2, p3 = st.columns(3)
        job_id_input = p1.text_input("岗位 ID（可选）", value=st.session_state.get("job_id", ""))
        limit = p2.slider("召回条数上限", 1, 20, 10)
        eval_top_n = p3.slider("精判候选人数", 1, 5, 3)

    b1, b2, b3, _ = st.columns([1.1, 1.3, 1.4, 1.6])
    parse_clicked = b1.button("解析 JD", type="primary", width="stretch")
    ingest_clicked = b2.button("解析并入库", width="stretch")
    recall_clicked = b3.button("检索人才库", width="stretch", disabled=not job_text.strip())

    if parse_clicked or ingest_clicked:
        resolved_id = job_id_input.strip() or f"job-web-{uuid.uuid4().hex[:8]}"
        job = None
        with st.status("解析 JD", expanded=True) as status:
            stage(status, "① 提交 JD 原文 → 后端结构化（含契约校验）")
            try:
                parsed = run_with_status(
                    status,
                    lambda: api.parse_job(job_text, job_id=resolved_id),
                    label="② 正在请求 LLM 解析 JD",
                )
                job = parsed.get("job") or {}
                st.session_state["parsed_job"] = job
                st.session_state["job_id"] = job.get("job_id") or resolved_id
                st.session_state.pop("recall", None)
                stage(status, f"③ 结构化完成：{len(job.get('requirements') or [])} 条要求", done=True)
                status.update(label=f"解析完成：{st.session_state['job_id']}", state="complete", expanded=False)
            except ApiError as exc:
                status.update(label="解析失败", state="error", expanded=True)
                st.error(exc.user_text())

        if ingest_clicked and job:
            with st.status("写入岗位库", expanded=True) as status:
                stage(status, "① 岗位结构化结果写 Qdrant（jobs_v1）")
                try:
                    result = run_with_status(status, lambda: api.ingest_job(job), label="② 正在写入向量库")
                    st.session_state["job_ingest"] = result
                    stage(status, f"③ 已入库：{result.get('chunks_indexed')} 个原文块", done=True)
                    status.update(label=f"已入库：{result.get('job_id')}", state="complete", expanded=False)
                    invalidate_cache()  # 岗位列表要看到新岗位
                except ApiError as exc:
                    status.update(label="入库失败", state="error", expanded=True)
                    st.error(exc.user_text())

    job = st.session_state.get("parsed_job")
    if job:
        basic = job.get("basic") or {}
        st.markdown(
            f'<div class="atm-line"><b>{short(basic.get("title"), 30) or "岗位"}</b> · '
            f'{basic.get("company") or "—"} · {basic.get("city") or "—"} · '
            f'{len(job.get("requirements") or [])} 条要求</div>',
            unsafe_allow_html=True,
        )
        with st.expander("结构化结果（requirements / 硬过滤）", expanded=False):
            st.dataframe(_requirements_rows(job), hide_index=True, width="stretch")
            st.caption("硬过滤（下推到 Qdrant Filter）：" + safe_json(job.get("hard_filters") or {}, 300).replace("\n", " "))
            st.code(safe_json(job, 3000), language="json")

    if recall_clicked:
        if not job:
            st.warning("先点「解析 JD」，检索需要结构化岗位。")
        else:
            with st.status("多路召回", expanded=True) as status:
                stage(status, "① JD → 4 路查询向量（bge-m3）")
                stage(status, "② Qdrant 硬过滤 + 多路召回 + RRF 融合")
                try:
                    recall = run_with_status(
                        status,
                        lambda: api.recall(job=job, job_id=st.session_state.get("job_id"), limit=limit),
                        label="③ 正在多路召回 + 融合排序",
                    )
                    st.session_state["recall"] = recall
                    for stale in ("thread_id", "report_id", "session", "report"):
                        st.session_state.pop(stale, None)
                    status.update(
                        label=f"召回到 {len(recall.get('candidates') or [])} 位候选人",
                        state="complete",
                        expanded=False,
                    )
                except ApiError as exc:
                    status.update(label="召回失败", state="error", expanded=True)
                    st.error(exc.user_text())

    # ---------------- 召回结果摘要 ----------------
    recall = st.session_state.get("recall")
    if recall:
        st.divider()
        section("召回结果", "命中排序来自 4 路向量 + RRF 融合；逐条判定在下一步做。")
        stats = recall.get("stats") or {}
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("召回候选", stats.get("returned", len(recall.get("candidates") or [])))
        m2.metric("融合前候选", stats.get("candidates_fused"))
        m3.metric("附带原文块", stats.get("chunks_attached"))
        m4.metric("命中通道数", len(stats.get("per_vector_hits") or {}))
        st.markdown(f'<div class="atm-hint">硬过滤：{recall_filter_line(recall)}</div>', unsafe_allow_html=True)

        if not (recall.get("candidates") or []):
            empty_state(
                "recall",
                "这次召回没有命中任何人",
                "硬过滤（城市 / 年限 / 学历 / 必备技能）在库侧先过滤，条件过严会直接筛空。",
                "下一步：放宽城市或年限，或先上传更多简历再检索。",
            )
        else:
            goto, analyze, _ = st.columns([1.2, 1.6, 2.2])
            if goto.button("查看候选结果 →", type="primary", width="stretch"):
                st.session_state["page"] = "候选结果列表"
                st.rerun()
            if analyze.button("召回 + 精判（真实 LLM）", width="stretch"):
                with st.status("召回 + 精判（真实 LLM）", expanded=True) as status:
                    stage(
                        status,
                        f"① 多路召回：已就绪（{len(recall.get('candidates') or [])} 位候选）",
                        done=True,
                    )
                    stage(status, f"② 正在请求 LLM 逐条精判（前 {eval_top_n} 位 · 每位约 5–15s）")
                    try:
                        session_payload = run_with_status(
                            status,
                            lambda: api.analyze(
                                st.session_state["job_id"],
                                job=st.session_state["parsed_job"],
                                limit=limit,
                                eval_top_n=eval_top_n,
                            ),
                            label="② 正在请求 LLM 逐条精判",
                        )
                    except ApiError as exc:
                        status.update(label="精判失败", state="error", expanded=True)
                        st.error(exc.user_text())
                        st.stop()
                    stage(status, "③ 证据回查 + 加权打分 + 生成报告草稿", done=True)
                    status.update(label="精判完成，已生成会话", state="complete", expanded=False)
                    st.session_state["thread_id"] = session_payload.get("thread_id")
                    st.session_state["session"] = session_payload
                    st.session_state["page"] = "匹配报告与人工审批"
                st.rerun()
