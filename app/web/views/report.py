"""匹配报告与人工审批：模型判定 → 人工决策（HITL）→ 正式可解释报告。"""

from __future__ import annotations

import json
from datetime import datetime

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.components import chips, page_header, section
from app.web.config import WebConfig
from app.web.display import (
    SESSION_STATUS_META,
    draft_candidate_rows,
    fmt_ratio,
    fmt_score,
    report_candidate_rows,
    report_header,
    report_requirement_rows,
    requirement_label_map,
    requirement_texts_from_report,
    safe_json,
    short,
    verdict_label,
    verdict_rows,
)

STATUS_TONE = {
    "AWAITING_REVIEW": "warn",
    "FINALIZED": "ok",
    "NEEDS_MANUAL_CHECK": "warn",
    "DRAFT": "idle",
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _log_review(decision: str, note: str, *, thread_id: str | None, report_id: str | None) -> None:
    log = st.session_state.setdefault("review_log", [])
    log.insert(
        0,
        {
            "时间": _now(),
            "决策": decision,
            "说明": short(note, 80) or "—",
            "会话": thread_id or "—",
            "报告": report_id or "—",
        },
    )


def _render_evidences(evidences: list[dict]) -> None:
    if not evidences:
        st.markdown('<div class="atm-hint">本条没有可用证据（UNMET / UNKNOWN 允许为空）。</div>', unsafe_allow_html=True)
        return
    for ev in evidences:
        badge = "✅ 已回查" if ev.get("verified") else "⚠️ 未通过回查"
        st.markdown(
            f'<div class="atm-quote"><div class="atm-hint">{badge} · {ev.get("chunk_id")} · '
            f"偏移 {ev.get('start_offset')}–{ev.get('end_offset')}</div>{short(ev.get('quote'), 400)}</div>",
            unsafe_allow_html=True,
        )


def _load_session(api: MatchApi, thread_id: str) -> dict | None:
    try:
        payload = api.session(thread_id)
    except ApiError as exc:
        st.error(exc.user_text())
        return None
    st.session_state["session"] = payload
    st.session_state["thread_id"] = thread_id
    if payload.get("job_id"):
        st.session_state["job_id"] = payload["job_id"]
    if payload.get("report_id"):
        st.session_state["report_id"] = payload["report_id"]
        _try_load_report(api, payload["report_id"])
    return payload


def _try_load_report(api: MatchApi, report_id: str | None) -> dict | None:
    if not report_id:
        return None
    try:
        report = api.report(report_id)
        st.session_state["report"] = report
        return report
    except ApiError as exc:
        st.warning(exc.user_text())
        return None


def _render_draft(session_payload: dict) -> None:
    status = session_payload.get("status") or ""
    section("模型判定结果", "每条要求都带判定与理由；证据是简历原文里的具体片段。")

    chips(
        [
            (SESSION_STATUS_META.get(status, status or "未知"), STATUS_TONE.get(status, "idle")),
            (f"重评 {session_payload.get('retry_count', 0)}/{session_payload.get('max_retries', 0)} 次", "idle"),
        ]
    )

    draft = session_payload.get("draft") or {}
    stats = draft.get("stats") or {}
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("候选人", stats.get("candidates", 0))
    m2.metric("要求条数", stats.get("requirements", 0))
    m3.metric("满足", stats.get("MET", 0))
    m4.metric("部分满足", stats.get("PARTIALLY_MET", 0))
    m5.metric("证据不足", stats.get("UNKNOWN", 0))

    if draft.get("candidates"):
        draft_rows = draft_candidate_rows(draft)
        st.dataframe(
            [{k: v for k, v in row.items() if k != "摘要"} for row in draft_rows],
            hide_index=True,
            width="stretch",
        )

    req_texts = {
        **requirement_texts_from_report(st.session_state.get("report")),
        **requirement_label_map(st.session_state.get("parsed_job")),
    }
    for cand in draft.get("candidates") or []:
        title = (
            f'{cand.get("candidate_id")} · {cand.get("summary", "")[:50] if cand.get("summary") else "（无摘要）"}'
        )
        with st.expander(title, expanded=cand is draft["candidates"][0]):
            if cand.get("degraded_reason"):
                st.warning("降级原因：" + str(cand["degraded_reason"]))
            st.dataframe(verdict_rows(cand, req_texts), hide_index=True, width="stretch")
            for verdict in cand.get("requirement_verdicts") or []:
                st.markdown(
                    f'{verdict_label(verdict.get("verdict"))} · `{verdict.get("requirement_id")}` '
                    f"— {short(verdict.get('rationale'), 140)}"
                )
                _render_evidences(verdict.get("evidences") or [])


def _render_review_actions(api: MatchApi, session_payload: dict) -> None:
    status = session_payload.get("status")
    thread_id = session_payload.get("thread_id")
    can_decide = status == "AWAITING_REVIEW"

    section("人工复核", "模型只给结论，是否采信由人决定；审批动作会写入留痕记录。")
    feedback = st.text_area(
        "审批意见",
        placeholder="例如：req-003 的证据只覆盖调用侧，请补充 LLM 结构化输出的校验环节。",
        height=90,
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        approve = st.button("Approve · 定稿", type="primary", disabled=not can_decide, width="stretch")
    with c2:
        reject = st.button("Reject · 拒绝", disabled=not can_decide, width="stretch")
    with c3:
        redo = st.button("打回重评", disabled=not can_decide, width="stretch")

    if approve:
        with st.spinner("定稿并生成正式报告 …"):
            try:
                api.review(thread_id, "approve", feedback or None)
                refreshed = api.session(thread_id)
                st.session_state["session"] = refreshed
                report_id = refreshed.get("report_id")
                st.session_state["report_id"] = report_id
                if report_id:
                    st.session_state["report"] = api.report(report_id)
                _log_review("APPROVE", feedback, thread_id=thread_id, report_id=report_id)
                st.success(f"已定稿：{report_id or '（报告生成中）'}")
            except ApiError as exc:
                st.error(exc.user_text())
        st.rerun()

    if reject:
        if not feedback.strip():
            st.warning("拒绝需要填写理由（会记入审批留痕）。")
        else:
            _log_review("REJECT", feedback, thread_id=thread_id, report_id=None)
            st.success("已记录拒绝意见。该候选人本次不进入定稿报告。")
            st.caption(
                "说明：后端审批契约只有 approve / re_evaluate 两种决策，"
                "拒绝在前端留痕、不改会话状态；如需让模型带反馈重跑，请用「打回重评」。"
            )

    if redo:
        if not feedback.strip():
            st.warning("打回重评需要填写具体反馈，否则后端会返回 422。")
        else:
            with st.spinner("带反馈重评中 …"):
                try:
                    api.review(thread_id, "re_evaluate", feedback)
                    st.session_state["session"] = api.session(thread_id)
                    _log_review("RE_EVALUATE", feedback, thread_id=thread_id, report_id=None)
                    st.success("已重评，草稿已刷新。")
                except ApiError as exc:
                    st.error(exc.user_text())
            st.rerun()

    if not can_decide:
        st.info(
            "当前会话不在待审状态："
            + ("已定稿，见下方正式报告。" if status == "FINALIZED" else "已达重评上限或已降级，需人工复核后重新发起。")
        )


def _render_report(report: dict) -> None:
    head = report_header(report)
    section("正式 MatchReport", "approve 之后落库的可解释报告，分数可按权重复算。")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("最高分", head["best_score"])
    m2.metric("平均分", head["average"])
    m3.metric("候选人数", head["candidates"])
    m4.metric("整体建议", head["recommendation"].split("（")[0])
    st.markdown(
        f'<div class="atm-hint">报告 {head["report_id"]} · 岗位 {head["job_id"]} · '
        f'会话 {head["thread_id"]} · 批准于 {head["approved_at"]}</div>',
        unsafe_allow_html=True,
    )

    scoring = report.get("scoring") or {}
    st.markdown(
        f'<div class="atm-hint">打分口径 {scoring.get("formula")}：MET={scoring.get("values", {}).get("MET")} / '
        f'PARTIALLY_MET={scoring.get("values", {}).get("PARTIALLY_MET")} / '
        f'UNMET={scoring.get("values", {}).get("UNMET")}，分母 = {scoring.get("denominator")}</div>',
        unsafe_allow_html=True,
    )

    st.dataframe(report_candidate_rows(report), hide_index=True, width="stretch")

    for cand in report.get("candidates") or []:
        label = verdict_label("MET") if (cand.get("total_score") or 0) >= 85 else ""
        with st.expander(
            f'{cand.get("candidate_id")} · 总分 {fmt_score(cand.get("total_score"))} · '
            f'{label} {cand.get("recommendation")}'.strip()
        ):
            stats = cand.get("stats") or {}
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("覆盖要求", f'{stats.get("scored", 0)}/{stats.get("requirements", 0)}')
            c2.metric("覆盖率", fmt_ratio(stats.get("coverage")))
            c3.metric("证据命中", f'{stats.get("verified_evidences", 0)}/{stats.get("evidences", 0)}')
            c4.metric("需人工复核", "是" if cand.get("needs_manual_check") else "否")
            if cand.get("risk_flags"):
                st.warning("风险标记：" + "、".join(cand["risk_flags"]))

            st.dataframe(report_requirement_rows(cand), hide_index=True, width="stretch")
            for item in cand.get("requirement_scores") or []:
                st.markdown(
                    f'{verdict_label(item.get("verdict"))} · `{item.get("requirement_id")}` '
                    f'（权重 {item.get("weight")}，贡献 {item.get("points")} 分）— '
                    f'{short(item.get("requirement_text"), 90)}'
                )
                _render_evidences(item.get("evidences") or [])

    st.download_button(
        "下载报告 JSON",
        data=json.dumps(report, ensure_ascii=False, indent=2),
        file_name=f'{report.get("report_id")}.json',
        mime="application/json",
    )
    with st.expander("原始报告 JSON", expanded=False):
        st.code(safe_json(report, 6000), language="json")


def render(api: MatchApi, config: WebConfig) -> None:
    page_header(
        "匹配报告与人工审批",
        "左侧是模型逐条判定与证据来源，右侧由人决定是否采信：Approve 定稿后生成加权匹配报告。",
        eyebrow="Step 4 · 决策",
    )

    session_payload = st.session_state.get("session")
    report = st.session_state.get("report")

    top = st.columns([4, 1, 1])
    with top[0]:
        thread_id = st.session_state.get("thread_id")
        st.markdown(
            f'<div class="atm-hint">当前会话：{thread_id or "—"}'
            + (f' · 报告 {st.session_state.get("report_id")}' if st.session_state.get("report_id") else "")
            + "</div>",
            unsafe_allow_html=True,
        )
    with top[1]:
        if st.button("刷新", width="content") and thread_id:
            _load_session(api, thread_id)
            st.rerun()
    with top[2]:
        if st.button("返回结果列表", width="content"):
            st.session_state["page"] = "候选结果列表"
            st.rerun()

    with st.expander("按 ID 加载历史会话 / 报告", expanded=False):
        manual_thread = st.text_input("会话 ID（thread_id）", value=st.session_state.get("thread_id", ""))
        col_a, col_b = st.columns(2)
        if col_a.button("加载会话") and manual_thread.strip():
            _load_session(api, manual_thread.strip())
            st.rerun()
        job_id = st.session_state.get("job_id")
        if col_b.button("按岗位查最近报告") and job_id:
            try:
                listing = api.reports(job_id, limit=5)
                reports = listing.get("reports") or []
                if reports:
                    st.session_state["report_id"] = reports[0]["report_id"]
                    _try_load_report(api, reports[0]["report_id"])
                    st.rerun()
                else:
                    st.info("该岗位还没有已审批的报告。")
            except ApiError as exc:
                st.error(exc.user_text())

    if session_payload:
        _render_draft(session_payload)
        st.divider()
        _render_review_actions(api, session_payload)

    log = st.session_state.get("review_log") or []
    if log:
        st.divider()
        section("审批留痕", "本次演示会话内的决策记录（approve 会同时写入后端报告库）。")
        st.dataframe(log, hide_index=True, width="stretch")

    report = st.session_state.get("report")
    if report:
        st.divider()
        _render_report(report)

    if not session_payload and not report:
        st.info("还没有可审批的会话。先到「JD 录入 & 人才库检索」跑一次「召回 + 精判」。")
        if st.button("去检索人才库 →", type="primary"):
            st.session_state["page"] = "JD 录入 & 人才库检索"
            st.rerun()
