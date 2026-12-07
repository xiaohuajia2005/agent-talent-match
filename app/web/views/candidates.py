"""候选人列表页：召回结果 + 精判判定分布 + 正式报告分数（有则合并展示）。"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig
from app.web.display import (
    fmt_score,
    recall_filter_line,
    recall_rows,
    recommendation_label,
    short,
    verdict_label,
)


def _draft_by_candidate(session_payload: dict | None) -> dict[str, dict]:
    if not session_payload:
        return {}
    draft = session_payload.get("draft") or {}
    return {c.get("candidate_id"): c for c in draft.get("candidates") or []}


def _report_by_candidate(report: dict | None) -> dict[str, dict]:
    if not report:
        return {}
    return {c.get("candidate_id"): c for c in report.get("candidates") or []}


def render(api: MatchApi, config: WebConfig) -> None:
    st.title("👥 候选人列表")
    st.caption("同一张表里对齐三件事：召回排序（RRF）、精判判定分布（HITL 草稿）、正式报告分数（审批后）。")

    recall = st.session_state.get("recall")
    session_payload = st.session_state.get("session")
    thread_id = st.session_state.get("thread_id")
    report = st.session_state.get("report")

    top = st.columns([2, 1, 1])
    with top[0]:
        st.caption("当前岗位：" + (st.session_state.get("job_id") or "（还没有）"))
    with top[1]:
        if st.button("刷新会话/报告"):
            if thread_id:
                try:
                    session_payload = api.session(thread_id)
                    st.session_state["session"] = session_payload
                except ApiError as exc:
                    st.error(exc.user_text())
            job_id = st.session_state.get("job_id")
            if job_id:
                try:
                    listing = api.reports(job_id, limit=5)
                    reports = listing.get("reports") or []
                    if reports:
                        st.session_state["report"] = api.report(reports[0]["report_id"])
                        report = st.session_state["report"]
                except ApiError as exc:
                    st.warning(exc.user_text())
            st.rerun()
    with top[2]:
        if st.button("去 JD 页"):
            st.session_state["page"] = "JD 录入与召回"
            st.rerun()

    if not recall:
        st.info("还没有召回结果。到「JD 录入与召回」解析 JD 并召回一次。")
        job_id = st.text_input("或直接按岗位 ID 查历史报告", value=st.session_state.get("job_id", ""))
        if job_id and st.button("查询报告列表"):
            try:
                listing = api.reports(job_id, limit=20)
                reports = listing.get("reports") or []
                st.dataframe(
                    [
                        {
                            "报告": r.get("report_id"),
                            "审批": r.get("approval_status"),
                            "候选人数": len(r.get("candidates") or []),
                            "批准时间": r.get("approved_at"),
                        }
                        for r in reports
                    ],
                    hide_index=True,
                )
            except ApiError as exc:
                st.error(exc.user_text())
        return

    st.caption("硬过滤：" + recall_filter_line(recall))
    draft_map = _draft_by_candidate(session_payload)
    report_map = _report_by_candidate(report)

    rows = []
    for item in recall_rows(recall):
        cid = item["候选人"]
        draft = draft_map.get(cid)
        scored = report_map.get(cid)
        counts = (draft or {}).get("verdict_counts") or {}
        rows.append(
            {
                "排名": item["排名"],
                "候选人": cid,
                "城市": item["城市"],
                "年限": item["年限"],
                "技能（前 4）": item["技能（前 4）"],
                "RRF": item["RRF"],
                "判定（满足/部分/不足）": (
                    f"{counts.get('MET', 0)} / {counts.get('PARTIALLY_MET', 0)} / {counts.get('UNKNOWN', 0)}"
                    if draft
                    else "待精判"
                ),
                "总分": fmt_score(scored.get("total_score")) if scored else "—",
                "等级": recommendation_label(scored.get("recommendation")) if scored else "待审批",
            }
        )
    st.dataframe(rows, hide_index=True)

    if session_payload:
        st.divider()
        st.subheader("精判判定分布")
        draft = session_payload.get("draft") or {}
        st.caption(f"会话 {thread_id} · 状态 {session_payload.get('status')}")
        stats = draft.get("stats") or {}
        cols = st.columns(5)
        cols[0].metric("候选人", stats.get("candidates"))
        cols[1].metric("要求条数", stats.get("requirements"))
        cols[2].metric("满足", stats.get("MET"))
        cols[3].metric("部分满足", stats.get("PARTIALLY_MET"))
        cols[4].metric("证据不足", stats.get("UNKNOWN"))
        st.caption(
            f"证据 {stats.get('evidences')} 条，其中通过回查 {stats.get('verified_evidences')} 条"
            f"（命中率 {stats.get('verified_evidences', 0) / max(1, stats.get('evidences', 1)):.0%}）"
        )

        for cand in draft.get("candidates") or []:
            with st.expander(f"{cand.get('candidate_id')} · {short(cand.get('summary'), 80)}"):
                st.write(cand.get("summary") or "（无摘要）")
                for verdict in cand.get("requirement_verdicts") or []:
                    st.markdown(
                        f"{verdict_label(verdict.get('verdict'))} · `{verdict.get('requirement_id')}` "
                        f"— {short(verdict.get('rationale'), 140)}"
                    )

    if report_map:
        st.divider()
        st.subheader("正式报告分数（approve 之后）")
        st.caption(f"报告 {report.get('report_id')} · 审批状态 {report.get('approval_status')}")
        if st.button("查看可解释报告详情 →"):
            st.session_state["page"] = "报告与审批"
            st.rerun()

    st.caption(f"API {config.api_base_url}")
