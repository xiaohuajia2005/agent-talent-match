"""报告与审批页：草稿逐条判定 + 证据回查 → HITL 决策 → 正式 MatchReport（可解释打分）。"""

from __future__ import annotations

import json

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig
from app.web.display import (
    SESSION_STATUS_META,
    draft_candidate_rows,
    evidence_rows,
    fmt_ratio,
    fmt_score,
    report_candidate_rows,
    report_header,
    report_requirement_rows,
    requirement_label_map,
    safe_json,
    short,
    verdict_label,
    verdict_rows,
)


def _render_evidences(evidences: list[dict]) -> None:
    if not evidences:
        st.caption("⚠️ 本条结论没有可用证据（UNMET / UNKNOWN 允许为空，但不可用于支撑 MET）。")
        return
    for ev in evidences:
        badge = "✅ 已回查" if ev.get("verified") else "⚠️ 未通过回查"
        st.markdown(f"{badge} · `{ev.get('chunk_id')}` · 偏移 {ev.get('start_offset')}–{ev.get('end_offset')}")
        st.code(short(ev.get("quote"), 400), language=None)


def _load_session(api: MatchApi, thread_id: str) -> dict | None:
    try:
        payload = api.session(thread_id)
    except ApiError as exc:
        st.error(exc.user_text())
        return None
    st.session_state["session"] = payload
    st.session_state["thread_id"] = thread_id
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


def render(api: MatchApi, config: WebConfig) -> None:
    st.title("📊 报告与人工审批")
    st.caption("草稿只陈述逐条判定与证据；approve 之后才生成可解释的正式报告（分数可复算）。")

    thread_input = st.text_input(
        "会话 ID（thread_id）",
        value=st.session_state.get("thread_id", ""),
        placeholder="thread-xxxxxxxxxxxx",
    )
    col_a, col_b, col_c = st.columns([1, 1, 2])
    if col_a.button("加载会话", type="primary") and thread_input:
        _load_session(api, thread_input.strip())
    job_id = st.session_state.get("job_id")
    if col_b.button("按岗位查最近报告") and job_id:
        try:
            listing = api.reports(job_id, limit=5)
            reports = listing.get("reports") or []
            if reports:
                st.session_state["report_id"] = reports[0]["report_id"]
                _try_load_report(api, reports[0]["report_id"])
            else:
                st.info("该岗位还没有已审批的报告。")
        except ApiError as exc:
            st.error(exc.user_text())
    with col_c:
        st.caption("没有会话？先到「JD 录入与召回」跑一次「召回 + 精判」。")

    session_payload = st.session_state.get("session")
    report = st.session_state.get("report")

    # ---------------- 草稿 + 审批 ----------------
    if session_payload:
        status = session_payload.get("status")
        st.subheader("① 精判草稿")
        cols = st.columns(4)
        cols[0].metric("状态", SESSION_STATUS_META.get(status, status or "—"))
        cols[1].metric("重评次数", f"{session_payload.get('retry_count', 0)}/{session_payload.get('max_retries', 0)}")
        cols[2].metric("会话", session_payload.get("thread_id"))
        cols[3].metric("岗位", session_payload.get("job_id"))

        recall_summary = session_payload.get("recall_summary") or {}
        if recall_summary:
            st.caption(
                f"本次消费素材：候选 {recall_summary.get('candidates')} 个 / 原文块 {recall_summary.get('chunks')} 个"
                + ("（存在降级候选）" if recall_summary.get("degraded") else "")
            )
        if session_payload.get("events"):
            st.caption("节点轨迹：" + " → ".join(session_payload["events"]))

        draft = session_payload.get("draft") or {}
        if draft.get("candidates"):
            st.dataframe(draft_candidate_rows(draft), hide_index=True)

        # 判定明细（用 job 原文补 requirement 文本）
        req_texts = requirement_label_map(st.session_state.get("parsed_job"))
        for cand in draft.get("candidates") or []:
            header = (
                f"{cand.get('candidate_id')} — "
                f"{cand.get('summary', '')[:60] if cand.get('summary') else '（无摘要）'}"
            )
            with st.expander(header, expanded=cand is draft["candidates"][0]):
                if cand.get("degraded_reason"):
                    st.warning("降级原因：" + str(cand["degraded_reason"]))
                st.dataframe(verdict_rows(cand, req_texts), hide_index=True)
                st.markdown("**证据片段（逐条回查）**")
                for verdict in cand.get("requirement_verdicts") or []:
                    st.markdown(
                        f"{verdict_label(verdict.get('verdict'))} · `{verdict.get('requirement_id')}` "
                        f"· {short(verdict.get('rationale'), 120)}"
                    )
                    _render_evidences(verdict.get("evidences") or [])

        st.divider()
        st.subheader("② 人工决策（HITL 闸门）")
        st.caption(
            "契约 `review_request.schema.json` 只有两种决策：`approve`（定稿并落库）与 "
            "`re_evaluate`（带反馈重评，最多 2 次）。「不通过/打回」走 `re_evaluate` + 反馈，"
            "不新增 reject 状态，避免改动既有状态机。"
        )
        feedback = st.text_area(
            "审批意见 / 重评反馈",
            placeholder="例如：req-003 的证据只覆盖了调用侧，补充说明 LLM 结构化输出的校验环节。",
            height=90,
        )
        can_decide = status == "AWAITING_REVIEW"
        col_ok, col_re = st.columns(2)
        if col_ok.button("✅ 通过并定稿（approve）", type="primary", disabled=not can_decide):
            with st.spinner("定稿并生成正式报告 …"):
                try:
                    api.review(session_payload["thread_id"], "approve", feedback or None)
                    refreshed = api.session(session_payload["thread_id"])
                    st.session_state["session"] = refreshed
                    report_id = refreshed.get("report_id")
                    st.session_state["report_id"] = report_id
                    if report_id:
                        st.session_state["report"] = api.report(report_id)
                    st.toast(f"已定稿：{report_id or '（报告尚未可查）'}", icon="✅")
                except ApiError as exc:
                    st.error(exc.user_text())
            st.rerun()

        if col_re.button("🔁 打回重评（re_evaluate）", disabled=not can_decide):
            if not feedback.strip():
                st.warning("`re_evaluate` 必须带非空反馈，否则后端会 422。")
            else:
                with st.spinner("带反馈重评中 …"):
                    try:
                        api.review(session_payload["thread_id"], "re_evaluate", feedback)
                        refreshed = api.session(session_payload["thread_id"])
                        st.session_state["session"] = refreshed
                        st.success("已重评，草稿已刷新。")
                    except ApiError as exc:
                        st.error(exc.user_text())
                st.rerun()

        if status != "AWAITING_REVIEW":
            st.info(
                "当前会话不在待审状态："
                + ("已定稿，见下方报告。" if status == "FINALIZED" else "降级/重评上限终止，需人工复核后重新发起。")
            )

    # ---------------- 正式报告 ----------------
    report = st.session_state.get("report")
    if report:
        st.divider()
        head = report_header(report)
        st.subheader("③ 正式 MatchReport（可解释打分）")
        cols = st.columns(5)
        cols[0].metric("总分最高", head["best_score"])
        cols[1].metric("平均分", head["average"])
        cols[2].metric("候选人数", head["candidates"])
        cols[3].metric("整体建议", head["recommendation"])
        cols[4].metric("审批", head["approval_status"])
        st.caption(
            f"报告 {head['report_id']} · 岗位 {head['job_id']} · 会话 {head['thread_id']} · 批准于 {head['approved_at']}"
        )

        scoring = report.get("scoring") or {}
        st.caption(
            f"打分口径：`{scoring.get('formula')}`，MET={scoring.get('values', {}).get('MET')} / "
            f"PARTIALLY_MET={scoring.get('values', {}).get('PARTIALLY_MET')} / "
            f"UNMET={scoring.get('values', {}).get('UNMET')}，分母 = {scoring.get('denominator')}"
        )

        snapshot = report.get("job_snapshot") or {}
        if snapshot:
            st.caption(
                "岗位快照："
                + " · ".join(
                    str(x)
                    for x in [
                        snapshot.get("title"),
                        snapshot.get("company"),
                        snapshot.get("city"),
                        f"{len(snapshot.get('requirements') or [])} 条要求",
                    ]
                    if x
                )
            )

        st.dataframe(report_candidate_rows(report), hide_index=True)

        for cand in report.get("candidates") or []:
            with st.expander(
                f"{cand.get('candidate_id')} · 总分 {fmt_score(cand.get('total_score'))} · "
                f"{verdict_label('MET') if cand.get('total_score', 0) >= 85 else ''} {cand.get('recommendation')}"
            ):
                stats = cand.get("stats") or {}
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("覆盖要求", f"{stats.get('scored', 0)}/{stats.get('requirements', 0)}")
                c2.metric("覆盖率", fmt_ratio(stats.get("coverage")))
                c3.metric("证据命中", f"{stats.get('verified_evidences', 0)}/{stats.get('evidences', 0)}")
                c4.metric("需人工复核", "是" if cand.get("needs_manual_check") else "否")
                if cand.get("risk_flags"):
                    st.warning("风险标记：" + "、".join(cand["risk_flags"]))

                st.dataframe(report_requirement_rows(cand), hide_index=True)

                for item in cand.get("requirement_scores") or []:
                    st.markdown(
                        f"{verdict_label(item.get('verdict'))} · `{item.get('requirement_id')}` "
                        f"（权重 {item.get('weight')}，贡献 {item.get('points')} 分）— "
                        f"{short(item.get('requirement_text'), 100)}"
                    )
                    _render_evidences(item.get("evidences") or [])

        st.download_button(
            "下载报告 JSON",
            data=json.dumps(report, ensure_ascii=False, indent=2),
            file_name=f"{report.get('report_id')}.json",
            mime="application/json",
        )
        with st.expander("原始报告 JSON"):
            st.code(safe_json(report, 6000), language="json")

    if not session_payload and not report:
        st.info("还没有加载任何会话或报告。可以粘贴 thread_id 加载，或在 JD 页跑一次精判。")

    st.caption(f"API {config.api_base_url}")
