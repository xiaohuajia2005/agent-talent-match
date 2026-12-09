"""候选结果列表：召回排序 + 精判结论 + 证据引用，卡片式一眼判强弱。"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import invalidate as invalidate_cache
from app.web.cache import report as cached_report
from app.web.cache import reports as cached_reports
from app.web.cache import session as cached_session
from app.web.components import (
    badge_html,
    chips,
    empty_state,
    page,
    quote_html,
    section,
    verified_badge_html,
)
from app.web.config import WebConfig
from app.web.display import (
    card_badge,
    evidence_highlights,
    fmt_ratio,
    gap_requirements,
    recall_filter_line,
    report_requirement_rows,
    requirement_label_map,
    requirement_texts_from_report,
    short,
    verdict_label,
    verdict_rows,
    verdict_summary_chips,
)
from app.web.library import mask_id


def _draft_map(session_payload: dict | None) -> dict[str, dict]:
    draft = (session_payload or {}).get("draft") or {}
    return {c.get("candidate_id"): c for c in draft.get("candidates") or []}


def _report_map(report: dict | None) -> dict[str, dict]:
    return {c.get("candidate_id"): c for c in (report or {}).get("candidates") or []}


def _candidate_meta(item: dict) -> dict:
    info = item.get("payload") or {}
    skills = info.get("skill_names") or []
    return {
        "city": info.get("city") or "—",
        "years": info.get("years_experience"),
        "skills": "、".join(skills[:4]) or "—",
    }


def _render_card(item: dict, draft: dict | None, scored: dict | None, req_texts: dict[str, str]) -> None:
    meta = _candidate_meta(item)
    cid = item.get("candidate_id")
    label, tone = card_badge(scored, draft)
    score = (scored or {}).get("total_score")

    with st.container(border=True):
        left, mid, right = st.columns([1.05, 1.5, 3.1])

        with left:
            if score is None:
                st.markdown('<div class="atm-score atm-score--pending">待评</div>', unsafe_allow_html=True)
            else:
                st.markdown(
                    f'<div class="atm-score">{float(score):.1f}<small>/ 100</small></div>',
                    unsafe_allow_html=True,
                )
            chips([(label, tone)] +
                  ([("需人工复核", "warn")] if (draft or scored or {}).get("needs_manual_check") else []))

        with mid:
            # 先算出年限文案：避免在单引号 f-string 里再嵌套同引号 f-string（Python 3.11 会 SyntaxError）
            years_text = "年限未知" if meta["years"] is None else f"{meta['years']:.0f} 年"
            st.markdown(
                f'<div class="atm-card-title">#{item.get("rank")} {mask_id(cid)}</div>'
                f'<div class="atm-hint">{meta["city"]} · '
                f'{years_text} · RRF {item.get("rrf_score", 0):.4f}</div>'
                f'<div class="atm-line" style="margin-top:8px">{meta["skills"]}</div>',
                unsafe_allow_html=True,
            )
            counts = verdict_summary_chips(draft)
            if counts:
                chips(counts)
            elif scored:
                st.caption("该候选人没有逐条判定明细")

        with right:
            highlights = evidence_highlights(scored or draft, limit=2)
            if highlights:
                for hl in highlights:
                    st.markdown(
                        f'{badge_html(hl["verdict"])} {verified_badge_html(hl["verified"])} '
                        f'<span class="atm-hint">{hl["requirement_id"]}</span>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(quote_html(hl["quote"]), unsafe_allow_html=True)
            else:
                st.markdown(
                    '<div class="atm-hint">暂无证据片段：先跑一次「召回 + 精判」。</div>',
                    unsafe_allow_html=True,
                )

        gaps = gap_requirements(scored or draft, limit=3)
        if gaps:
            st.markdown(
                '<div class="atm-hint">待补强：'
                + "；".join(f'{g["requirement_id"]} {g["label"]}' for g in gaps)
                + "</div>",
                unsafe_allow_html=True,
            )

        with st.expander("展开完整可解释报告", expanded=False):
            if scored:
                stats = scored.get("stats") or {}
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("覆盖要求", f"{stats.get('scored', 0)}/{stats.get('requirements', 0)}")
                m2.metric("覆盖率", fmt_ratio(stats.get("coverage")))
                m3.metric("证据命中", f"{stats.get('verified_evidences', 0)}/{stats.get('evidences', 0)}")
                m4.metric("需人工复核", "是" if scored.get("needs_manual_check") else "否")
                if scored.get("risk_flags"):
                    st.warning("风险标记：" + "、".join(scored["risk_flags"]))
                st.dataframe(report_requirement_rows(scored), hide_index=True, width="stretch")
                for requirement in scored.get("requirement_scores") or []:
                    st.markdown(
                        f'{verdict_label(requirement.get("verdict"))} · `{requirement.get("requirement_id")}` '
                        f'（权重 {requirement.get("weight")}，贡献 {requirement.get("points")} 分）— '
                        f'{short(requirement.get("requirement_text"), 90)}'
                    )
                    for ev in requirement.get("evidences") or []:
                        st.markdown(verified_badge_html(ev.get("verified")), unsafe_allow_html=True)
                        st.markdown(
                            quote_html(
                                short(ev.get("quote"), 400),
                                f'{ev.get("chunk_id")} · 偏移 {ev.get("start_offset")}–{ev.get("end_offset")}',
                                highlight=True,
                                warn=ev.get("verified") is False,
                            ),
                            unsafe_allow_html=True,
                        )
            elif draft:
                st.markdown(f'**精判摘要**：{draft.get("summary") or "（无摘要）"}')
                st.dataframe(verdict_rows(draft, req_texts), hide_index=True, width="stretch")
                for verdict in draft.get("requirement_verdicts") or []:
                    st.markdown(
                        f'{verdict_label(verdict.get("verdict"))} · `{verdict.get("requirement_id")}` '
                        f'— {short(verdict.get("rationale"), 140)}'
                    )
                    for ev in verdict.get("evidences") or []:
                        st.markdown(verified_badge_html(ev.get("verified")), unsafe_allow_html=True)
                        st.markdown(
                            quote_html(
                                short(ev.get("quote"), 300),
                                str(ev.get("chunk_id") or ""),
                                highlight=True,
                                warn=ev.get("verified") is False,
                            ),
                            unsafe_allow_html=True,
                        )
            else:
                st.info("这位候选人还没精判：回「JD 录入 & 人才库检索」点一次「召回 + 精判」。")


def render(api: MatchApi, config: WebConfig) -> None:
    page(
        "候选结果列表",
        "每条卡片给出匹配分、匹配标签与命中证据；展开可看逐条要求的判定与原文引用。",
        "Step 3 · 结果",
        step="judge",
        done=("upload", "recall"),
    )

    recall = st.session_state.get("recall")
    session_payload = st.session_state.get("session")
    report = st.session_state.get("report")
    thread_id = st.session_state.get("thread_id")

    top = st.columns([3, 1, 1])
    with top[0]:
        st.markdown(
            f'<div class="atm-hint">当前岗位：{st.session_state.get("job_id") or "—"}'
            + (f' · 会话 {thread_id}' if thread_id else "")
            + "</div>",
            unsafe_allow_html=True,
        )
    with top[1]:
        if st.button("刷新结果", width="content"):
            invalidate_cache()  # 手动刷新：先清缓存再拉，否则 30s 内还是旧会话
            if thread_id:
                try:
                    st.session_state["session"] = cached_session(api.base_url, api.timeout, thread_id, token=api.token)
                except ApiError as exc:
                    st.warning(exc.user_text())
            job_id = st.session_state.get("job_id")
            if job_id:
                try:
                    listing = cached_reports(api.base_url, api.timeout, job_id, 5, token=api.token)
                    reports = listing.get("reports") or []
                    if reports:
                        st.session_state["report_id"] = reports[0]["report_id"]
                        st.session_state["report"] = cached_report(
                            api.base_url,
                            api.timeout,
                            reports[0]["report_id"],
                            token=api.token,
                        )
                except ApiError:
                    pass
            st.rerun()
    with top[2]:
        if st.button("返回检索", width="content"):
            st.session_state["page"] = "JD 录入 & 人才库检索"
            st.rerun()

    if not recall:
        empty_state(
            "recall",
            "还没有召回结果",
            "召回需要一份结构化 JD：先解析 JD，再让 4 路向量去人才库里找人。",
            "下一步：去「JD 录入 & 人才库检索」点「解析 JD」→「检索人才库」。",
        )
        if st.button("去录入 JD →", type="primary"):
            st.session_state["page"] = "JD 录入 & 人才库检索"
            st.rerun()
        return

    section("召回概览", "排序来自 4 路命名向量 + RRF；判定来自 LangGraph 精判。")
    stats = recall.get("stats") or {}
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("召回候选", stats.get("returned", len(recall.get("candidates") or [])))
    m2.metric("融合前候选", stats.get("candidates_fused"))
    m3.metric("附带原文块", stats.get("chunks_attached"))
    m4.metric("精判状态", "已精判" if session_payload else "待精判")
    st.markdown(f'<div class="atm-hint">硬过滤：{recall_filter_line(recall)}</div>', unsafe_allow_html=True)

    draft_map = _draft_map(session_payload)
    report_map = _report_map(report)
    req_texts = {
        **requirement_texts_from_report(st.session_state.get("report")),
        **requirement_label_map(st.session_state.get("parsed_job")),
    }

    for item in recall.get("candidates") or []:
        cid = item.get("candidate_id")
        _render_card(item, draft_map.get(cid), report_map.get(cid), req_texts)

    if report_map:
        st.divider()
        if st.button("去审批页查看正式报告 →", type="primary"):
            st.session_state["page"] = "匹配报告与人工审批"
            st.rerun()
