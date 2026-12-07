"""JD 录入 & 人才库检索页：人才库存量总览 → JD 结构化 → 多路召回（→ 精判）。"""

from __future__ import annotations

import uuid

import pandas as pd
import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.components import chips_html, empty_state, page, pill_html, section
from app.web.config import WebConfig
from app.web.display import recall_filter_line, safe_json, short
from app.web.library import (
    TalentLibrary,
    TalentLibraryError,
    aggregate_profiles,
    filter_profiles,
    profile_rows,
)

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
    page(
        "JD 录入 & 人才库检索",
        "上半部分看人才库存量，下半部分输入岗位描述：先把 JD 结构化，再去人才库里检索合适的人。",
        "Step 2 · 检索",
        step="recall",
        done=("upload",),
    )

    st.markdown(
        f'<div class="atm-line">{pill_html("上传简历", "info")} = 新增入库；'
        f'{pill_html("录入 JD", "warn")} = 在已入库的人才里按岗位要求检索。</div>',
        unsafe_allow_html=True,
    )

    # ---------------- 人才库概览 ----------------
    section("人才库概览", "存量简历的标签画像，用来判断检索结果是否符合预期。")
    if st.button("刷新人才库", width="content"):
        _load_profiles.clear()
        st.rerun()

    try:
        profiles = _load_profiles(config.qdrant_url, "candidates_v1")
        aggregate = aggregate_profiles(profiles)
        _render_pool(profiles, aggregate)
    except TalentLibraryError as exc:
        st.warning(f"{exc}；人才库面板暂不可用，可继续录入 JD 并召回。")
    except Exception as exc:  # noqa: BLE001 - 只读视图，任何异常都不该挡住主链路
        st.warning(f"人才库读取失败：{exc}")

    # ---------------- JD 录入 ----------------
    st.divider()
    section("录入岗位描述", "文本会先过 LLM 结构化（requirements + 硬过滤条件），再用于召回与精判。")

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
        with st.spinner("LLM 解析 JD …（约 10–40s）"):
            try:
                parsed = api.parse_job(job_text, job_id=resolved_id)
                job = parsed.get("job") or {}
                st.session_state["parsed_job"] = job
                st.session_state["job_id"] = job.get("job_id") or resolved_id
                st.session_state.pop("recall", None)
                st.success(f"解析完成：{st.session_state['job_id']}")
            except ApiError as exc:
                st.error(exc.user_text())
                job = None

        if ingest_clicked and job:
            with st.spinner("写入岗位库 …"):
                try:
                    result = api.ingest_job(job)
                    st.session_state["job_ingest"] = result
                    st.success(f"已入库：{result.get('job_id')}（{result.get('chunks_indexed')} 个原文块）")
                except ApiError as exc:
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
            with st.spinner("多路召回 + RRF 融合 …"):
                try:
                    recall = api.recall(job=job, job_id=st.session_state.get("job_id"), limit=limit)
                    st.session_state["recall"] = recall
                    st.session_state.pop("thread_id", None)
                    st.session_state.pop("report_id", None)
                    st.session_state.pop("session", None)
                    st.session_state.pop("report", None)
                    st.success(f"召回到 {len(recall.get('candidates') or [])} 位候选人")
                except ApiError as exc:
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
                with st.spinner("逐条判定 + 证据回查 …（每个候选人约 5–15s）"):
                    try:
                        session_payload = api.analyze(
                            st.session_state["job_id"],
                            job=st.session_state["parsed_job"],
                            limit=limit,
                            eval_top_n=eval_top_n,
                        )
                        st.session_state["thread_id"] = session_payload.get("thread_id")
                        st.session_state["session"] = session_payload
                        st.session_state["page"] = "匹配报告与人工审批"
                    except ApiError as exc:
                        st.error(exc.user_text())
                        st.stop()
                st.rerun()
