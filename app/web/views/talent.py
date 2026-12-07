"""人才库：姓名首字母排序的六列人才表 → 人才详情（LLM 评价 / 人工备注 / 简历原件）。

数据全部来自后端只读接口（/talent、/talent/{id}），前端不直连数据库。
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.components import chips, detail_head, kpis, page_head, section, verdict_row
from app.web.config import WebConfig
from app.web.display import short

RECOMMENDATION_TEXT = {
    "STRONG_MATCH": "强匹配",
    "MATCH": "匹配",
    "WEAK_MATCH": "弱匹配",
    "NO_MATCH": "不匹配",
}


def _recommendation_tone(value: str) -> str:
    return {
        "STRONG_MATCH": "ok",
        "MATCH": "ok",
        "WEAK_MATCH": "warn",
        "NO_MATCH": "err",
    }.get(value or "", "idle")


def _pct(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.0f}%"
    except (TypeError, ValueError):
        return "—"


def _score(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return "—"


def _table(rows: list[dict]) -> str | None:
    frame = pd.DataFrame(
        {
            "姓名": [row["name"] for row in rows],
            "投递岗位": [row["job_title"] for row in rows],
            "招聘类型": [row["employment_type"] for row in rows],
            "性别": [row["gender"] for row in rows],
            "LLM 评分": [_score(row.get("llm_score")) for row in rows],
            "匹配度": [_pct(row.get("match_pct")) for row in rows],
        }
    )
    event = st.dataframe(
        frame,
        width="stretch",
        hide_index=True,
        height=min(38 * (len(rows) + 1) + 6, 620),
        on_select="rerun",
        selection_mode="single-row",
        key="talent_table",
        column_config={
            "姓名": st.column_config.TextColumn(
                "姓名", width="small", help="按姓名首字母排序（中文取拼音首字母），同字母内按姓名排"
            ),
            "投递岗位": st.column_config.TextColumn(
                "投递岗位", width="medium", help="取该候选人最近一份正式报告的岗位；岗位已下线时退回报告里的岗位快照"
            ),
            "招聘类型": st.column_config.TextColumn(
                "招聘类型", width="small", help="工作年限 ≤1 年或简历含应届/校招字样判校招，其余判社招"
            ),
            "性别": st.column_config.TextColumn(
                "性别", width="small", help="只在简历写明「性别」时展示；缺失显示 —，不做推断"
            ),
            "LLM 评分": st.column_config.TextColumn(
                "LLM 评分", width="small", help="报告 total_score（0–100），加权口径见 docs/weights.md"
            ),
            "匹配度": st.column_config.TextColumn(
                "匹配度", width="small", help="命中要求占比 = stats.coverage × 100，来自同一份报告"
            ),
        },
    )
    selected = getattr(event, "selection", None)
    picked = list(getattr(selected, "rows", []) or [])
    if picked:
        return rows[picked[0]]["candidate_id"]
    return None


def _render_note(api: MatchApi, candidate_id: str, note: dict) -> None:
    section("人工备注")
    text = st.text_area(
        "备注",
        value=note.get("note") or "",
        height=120,
        placeholder="例如：沟通顺畅，安排一面；薪资预期偏高。",
        label_visibility="collapsed",
    )
    left, right = st.columns([1, 2])
    with left:
        if st.button("保存备注", type="primary"):
            try:
                api.save_note(candidate_id, text)
            except ApiError as exc:
                st.error(exc.user_text())
            else:
                st.success("已保存")
                st.rerun()
    with right:
        if note.get("updated_at"):
            st.caption(f"最近更新：{note['updated_at'][:19].replace('T', ' ')}（UTC）")


def _render_resume(api: MatchApi, candidate_id: str, resume: dict | None) -> None:
    section("简历原件")
    if resume:
        st.caption(f'{resume.get("filename")} · {resume.get("size_bytes", 0) // 1024} KB · 存于业务库 BLOB')
        try:
            data = api.resume_bytes(candidate_id)
        except ApiError as exc:
            st.warning(exc.user_text())
        else:
            shown = False
            if hasattr(st, "pdf"):
                try:
                    st.pdf(data, height=520)
                    shown = True
                except Exception:  # noqa: BLE001 - 未装 streamlit-pdf 时退回 iframe 预览
                    shown = False
            if not shown:
                # 兜底：后端按 inline 返回 PDF，直接塞进 iframe，浏览器自带阅读器渲染
                url = f"{api.base_url}/talent/{candidate_id}/resume"
                st.components.v1.iframe(url, height=520)
                st.caption("若上方空白，说明浏览器不允许内嵌预览，可用下面的下载按钮。")
            st.download_button(
                "下载简历 PDF",
                data,
                file_name=resume.get("filename") or "resume.pdf",
                mime="application/pdf",
            )
        return

    st.info("这位候选人的原件还没入库（历史数据）。补传一次即可在库里长期保存。")
    uploaded = st.file_uploader("补传简历 PDF", type=["pdf"], key=f"resume-upload-{candidate_id}")
    if uploaded is not None and st.button("保存原件到数据库"):
        try:
            api.upload_resume(candidate_id, uploaded.name, uploaded.getvalue())
        except ApiError as exc:
            st.error(exc.user_text())
        else:
            st.success("原件已入库")
            st.rerun()


def _render_llm_review(detail: dict) -> None:
    score = detail.get("score") or {}
    report = detail.get("report_detail") or {}
    section("LLM 评价")

    top = st.columns(3)
    top[0].metric("LLM 评分", _score(score.get("total_score")))
    top[1].metric("匹配度", _pct((score.get("coverage") or 0) * 100 if score.get("coverage") is not None else None))
    top[2].metric("结论", RECOMMENDATION_TEXT.get(score.get("recommendation") or "", score.get("recommendation") or "—"))

    if not report:
        st.warning("该候选人还没有正式匹配报告：先跑一次「智能匹配 → 召回 + 精判」，再审批出报告。")
        return

    stats = report.get("stats") or {}
    chips(
        [
            (f"覆盖要求 {stats.get('scored', 0)}/{stats.get('requirements', 0)}", "info"),
            ("需人工复核" if report.get("needs_manual_check") else "无需复核",
             "warn" if report.get("needs_manual_check") else "ok"),
            (f"报告 {report.get('report_id')}", "idle"),
        ]
    )
    if report.get("risk_flags"):
        st.warning("风险标记：" + "、".join(str(flag) for flag in report["risk_flags"]))
    if report.get("summary"):
        st.markdown(f"**一句话结论**：{report['summary']}")

    rows = report.get("requirement_scores") or []
    if not rows:
        st.caption("报告里没有逐条判定明细。")
        return
    with st.expander(f"逐条判定与证据（{len(rows)} 条）", expanded=True):
        for item in rows:
            evidences = item.get("evidences") or []
            quote_text = ""
            if evidences:
                first = evidences[0]
                quote_text = f'证据：{short(first.get("quote"), 120)}（{first.get("chunk_id")} · 偏移 {first.get("start_offset")}–{first.get("end_offset")}）'
            verdict_row(
                item.get("verdict"),
                str(item.get("requirement_id") or ""),
                short(item.get("requirement_text"), 110),
                f'{item.get("points", 0)} 分',
                quote_text,
            )


def _render_detail(api: MatchApi, candidate_id: str) -> None:
    if st.button("‹ 返回人才库"):
        st.session_state.pop("talent_cid", None)
        st.rerun()

    try:
        detail = api.talent_detail(candidate_id)
    except ApiError as exc:
        st.error(exc.user_text())
        return

    candidate = detail.get("candidate") or {}
    years = candidate.get("years_experience")
    years_text = "年限未知" if years is None else f"{float(years):.0f} 年经验"
    meta = " · ".join(
        part
        for part in (
            candidate.get("target_title") or "",
            candidate.get("city") or "",
            years_text,
            candidate.get("education") or "",
            candidate.get("employment_type") or "",
        )
        if part
    )
    tags = [(candidate.get("employment_type") or "类型未填", "info"), (candidate.get("gender") or "性别未填", "idle")]
    detail_head(candidate.get("name") or "未解析姓名", meta, tags)

    left, right = st.columns([1.55, 1])
    with left:
        _render_llm_review(detail)
    with right:
        _render_note(api, candidate_id, detail.get("note") or {})
        _render_resume(api, candidate_id, detail.get("resume"))

    if candidate.get("skills"):
        section("技能标签")
        chips([(skill, "idle") for skill in candidate["skills"][:16]])


def render(api: MatchApi, config: WebConfig) -> None:
    candidate_id = st.session_state.get("talent_cid")
    if candidate_id:
        _render_detail(api, candidate_id)
        return

    try:
        payload = api.talent()
    except ApiError as exc:
        st.error(exc.user_text())
        return

    rows = payload.get("candidates") or []
    page_head("人才库", "按姓名首字母排序；点任意一行进入人才详情，可看 LLM 评价、写备注、查简历原件。")

    if payload.get("warning"):
        st.warning(payload["warning"])

    scored = [row for row in rows if row.get("llm_score") is not None]
    matched = [row for row in scored if row.get("match_pct") is not None]
    avg_match = round(sum(row["match_pct"] for row in matched) / len(matched), 1) if matched else None
    kpis(
        [
            (len(rows), "人才总数"),
            (len(scored), "已出评分"),
            (_pct(avg_match), "平均匹配度"),
            (len([row for row in rows if row.get("note")]), "已写备注"),
        ]
    )

    if not rows:
        st.info("人才库为空：先去「简历入库」上传 PDF，或跑一次补档脚本 scripts/backfill_talent.py。")
        return

    initials = [group["initial"] for group in payload.get("groups") or []]
    picked_letter = st.radio(
        "按首字母筛选",
        ["全部"] + initials,
        horizontal=True,
        label_visibility="collapsed",
        key="talent-initial",
    )
    view = rows if picked_letter == "全部" else [row for row in rows if row.get("initial") == picked_letter]

    picked = _table(view)
    if picked:
        st.session_state["talent_cid"] = picked
        st.rerun()

    st.caption(f"共 {len(view)} 人")
