"""匹配报告与人工审批：模型判定 → 人工决策（HITL）→ 正式可解释报告。

视觉约定（docs/frontend-style.md）：
- 每条结论用判定徽章 + 置信度 + 证据引文；点「看原文」才展开，命中句用 <mark> 高亮；
- 未通过回查的证据用警示徽章，并说明「不计入证据命中 / 可能整条降级为 UNKNOWN」；
- 页面不写自己的 <style>，所有样式来自 assets/css/global.css。
"""

from __future__ import annotations

import json
from datetime import datetime

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import invalidate as invalidate_cache
from app.web.cache import report as cached_report
from app.web.cache import reports as cached_reports
from app.web.cache import session as cached_session
from app.web.components import (
    badge_html,
    chips,
    confidence_html,
    empty_state,
    page,
    quote_html,
    section,
    verified_badge_html,
)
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
from app.web.progress import run_with_status, stage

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


# ---------------- 证据与结论 ----------------
def _evidence_meta(ev: dict) -> str:
    return (
        f'{ev.get("chunk_id")} · 偏移 {ev.get("start_offset")}–{ev.get("end_offset")}'
        f' · 相似度 {ev.get("score") if ev.get("score") is not None else "—"}'
    )


def _render_evidences(evidences: list[dict], *, highlight: bool = True) -> None:
    if not evidences:
        st.markdown(
            '<div class="atm-hint">本条没有可用证据（UNMET / UNKNOWN 允许为空）。</div>',
            unsafe_allow_html=True,
        )
        return
    for ev in evidences:
        verified = ev.get("verified")
        st.markdown(
            f'<div style="margin:2px 0 2px">{verified_badge_html(verified)}</div>',
            unsafe_allow_html=True,
        )
        st.markdown(
            quote_html(short(ev.get("quote"), 400), _evidence_meta(ev), highlight=highlight, warn=verified is False),
            unsafe_allow_html=True,
        )
        if verified is False:
            st.markdown(
                '<div class="atm-hint">这条引用未通过 exact-match 回查：不计入证据命中；'
                "若本条没有任何已回查证据，整条会按 UNKNOWN 计 0 分且不进分母（ADR-0002 §2.4）。</div>",
                unsafe_allow_html=True,
            )


def _render_requirement(item: dict, req_texts: dict[str, str], *, state_key: str) -> None:
    """一条要求：判定徽章 + 置信度 + 权重/贡献 + 可展开的原文引文。"""
    verdict = item.get("verdict")
    rid = str(item.get("requirement_id") or "")
    weight = item.get("weight")
    points = item.get("points")
    text = item.get("requirement_text") or req_texts.get(rid) or ""

    left, right = st.columns([6, 1])
    with left:
        meta_bits = [rid] if rid else []
        if weight is not None:
            meta_bits.append(f"权重 {weight}")
        if points is not None:
            meta_bits.append(f"贡献 {points} 分")
        st.markdown(
            f'{badge_html(verdict or "UNKNOWN")} '
            f'<span class="atm-hint">{" · ".join(meta_bits)}</span> '
            + confidence_html(item.get("confidence") or item.get("confidence_score"))
            + (f'<div class="atm-line" style="margin-top:4px">{short(text, 120)}</div>' if text else ""),
            unsafe_allow_html=True,
        )
    with right:
        show = st.toggle("看原文", key=f"hl_{state_key}_{rid}", value=False)

    if show:
        _render_evidences(item.get("evidences") or [])
    elif item.get("verdict") not in (None, "MET"):
        st.markdown(
            f'<div class="atm-hint">{short(item.get("rationale"), 120) or "模型未给出理由"}'
            f'{"；证据未通过回查" if item.get("evidences") and not any(e.get("verified") for e in item["evidences"]) else ""}</div>',
            unsafe_allow_html=True,
        )


def _has_verified_evidence(cand: dict) -> bool:
    for item in cand.get("requirement_scores") or cand.get("requirement_verdicts") or []:
        for ev in item.get("evidences") or []:
            if ev.get("verified") is True:
                return True
    return False


# ---------------- 会话 / 报告 ----------------
def _load_session(api: MatchApi, thread_id: str) -> dict | None:
    try:
        payload = cached_session(api.base_url, api.timeout, thread_id, token=api.token)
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
        report = cached_report(api.base_url, api.timeout, report_id, token=api.token)
        st.session_state["report"] = report
        return report
    except ApiError as exc:
        st.warning(exc.user_text())
        return None


def _render_draft(session_payload: dict) -> None:
    status = session_payload.get("status") or ""
    section("模型判定结果", "每条要求都带判定与理由；证据是简历原文里的具体片段，默认收起。")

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
    candidates = draft.get("candidates") or []
    for index, cand in enumerate(candidates):
        cid = cand.get("candidate_id") or f"cand-{index}"
        title = f'{cid} · {short(cand.get("summary"), 60) or "（无摘要）"}'
        with st.expander(title, expanded=index == 0):
            if cand.get("degraded_reason"):
                st.warning("降级原因：" + str(cand["degraded_reason"]))
            if not _has_verified_evidence(cand):
                empty_state(
                    "evidence",
                    "这位候选人没有任何通过回查的证据",
                    "模型给出的结论缺少可核对的原文引用，因此相关要求按 UNKNOWN 计入覆盖率口径。",
                    "下一步：用下面的「打回重评」补充 JD 要求或换一份简历再试。",
                )
            st.markdown(
                '<div class="atm-hint">置信度：数据未接入——后端判定结果暂未输出 confidence 字段（见 backlog P2-06）。</div>',
                unsafe_allow_html=True,
            )
            st.dataframe(verdict_rows(cand, req_texts), hide_index=True, width="stretch")
            for position, verdict in enumerate(cand.get("requirement_verdicts") or []):
                _render_requirement(verdict, req_texts, state_key=f"draft{index}{position}")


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
        with st.status("定稿并生成正式报告", expanded=True) as status:
            stage(status, "① 写入审批留痕（approve）")
            try:
                run_with_status(
                    status,
                    lambda: api.review(thread_id, "approve", feedback or None),
                    label="② 正在定稿 + 构建正式报告",
                )
                invalidate_cache()  # 会话状态、报告列表都变了
                stage(status, "③ 刷新会话与正式报告")
                refreshed = api.session(thread_id)
                st.session_state["session"] = refreshed
                report_id = refreshed.get("report_id")
                st.session_state["report_id"] = report_id
                if report_id:
                    st.session_state["report"] = api.report(report_id)
                _log_review("APPROVE", feedback, thread_id=thread_id, report_id=report_id)
                status.update(
                    label=f"已定稿：{report_id or '（报告生成中）'}",
                    state="complete",
                    expanded=False,
                )
            except ApiError as exc:
                status.update(label="定稿失败", state="error", expanded=True)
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
            with st.status("带反馈重评", expanded=True) as status:
                stage(status, "① 提交反馈（re_evaluate），沿用同一会话与 checkpoint")
                try:
                    run_with_status(
                        status,
                        lambda: api.review(thread_id, "re_evaluate", feedback),
                        label="② 正在带反馈重跑精判",
                    )
                    invalidate_cache()
                    stage(status, "③ 刷新草稿", done=True)
                    st.session_state["session"] = api.session(thread_id)
                    _log_review("RE_EVALUATE", feedback, thread_id=thread_id, report_id=None)
                    status.update(label="已重评，草稿已刷新", state="complete", expanded=False)
                except ApiError as exc:
                    status.update(label="重评失败", state="error", expanded=True)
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

    for index, cand in enumerate(report.get("candidates") or []):
        with st.expander(
            f'{cand.get("candidate_id")} · 总分 {fmt_score(cand.get("total_score"))} · {cand.get("recommendation")}',
            expanded=index == 0,
        ):
            stats = cand.get("stats") or {}
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("覆盖要求", f'{stats.get("scored", 0)}/{stats.get("requirements", 0)}')
            c2.metric("覆盖率", fmt_ratio(stats.get("coverage")))
            c3.metric("证据命中", f'{stats.get("verified_evidences", 0)}/{stats.get("evidences", 0)}')
            c4.metric("需人工复核", "是" if cand.get("needs_manual_check") else "否")
            if cand.get("risk_flags"):
                st.warning("风险标记：" + "、".join(cand["risk_flags"]))

            if not _has_verified_evidence(cand):
                empty_state(
                    "evidence",
                    "该候选人没有通过回查的证据",
                    "报告里所有结论都缺少可核对的原文引用，分数只反映“有判定”的部分。",
                    "下一步：回到 JD 页重跑一次召回 + 精判，或换用文本层完整的 PDF。",
                )

            st.markdown(
                '<div class="atm-hint">置信度：数据未接入——报告 schema 暂未包含 confidence 字段（见 backlog P2-06）。</div>',
                unsafe_allow_html=True,
            )
            st.dataframe(report_requirement_rows(cand), hide_index=True, width="stretch")
            for position, item in enumerate(cand.get("requirement_scores") or []):
                _render_requirement(item, {}, state_key=f"report{index}{position}")

    st.download_button(
        "下载报告 JSON",
        data=json.dumps(report, ensure_ascii=False, indent=2),
        file_name=f'{report.get("report_id")}.json',
        mime="application/json",
    )
    with st.expander("原始报告 JSON", expanded=False):
        st.code(safe_json(report, 6000), language="json")


def render(api: MatchApi, config: WebConfig) -> None:
    session_payload = st.session_state.get("session")
    report = st.session_state.get("report")
    step = "report" if report else ("review" if session_payload else "judge")

    page(
        "匹配报告与人工审批",
        "左边是模型逐条判定与证据来源，右边由人决定是否采信：Approve 定稿后才生成可复算的加权报告。",
        "Step 4 · 决策",
        step=step,
        done=("upload", "recall", "judge"),
    )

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
                listing = cached_reports(api.base_url, api.timeout, job_id, 5, token=api.token)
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
        empty_state(
            "evidence",
            "还没有可审批的会话",
            "审批页需要一个处于 AWAITING_REVIEW 的 LangGraph 会话；它来自「召回 + 精判」。",
            "下一步：去 JD 页点「召回 + 精判」，或在上面按 thread_id 加载历史会话。",
        )
        if st.button("去检索人才库 →", type="primary"):
            st.session_state["page"] = "JD 录入 & 人才库检索"
            st.rerun()
