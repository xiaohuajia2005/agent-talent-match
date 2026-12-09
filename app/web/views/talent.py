"""人才库：手机通讯录式浏览（A-Z 索引 + 人物卡片）→ 人才详情（LLM 评价 / 备注 / 简历原件）。

数据全部来自后端只读接口（/talent、/talent/{id}），前端不直连数据库。
"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import invalidate as invalidate_cache
from app.web.cache import talent as cached_talent
from app.web.cache import talent_detail as cached_talent_detail
from app.web.components import (
    alpha,
    chips,
    contact_card,
    detail_head,
    kpis,
    page_head,
    section,
    verdict_row,
)
from app.web.config import WebConfig
from app.web.display import short
from app.web.progress import flash, show_flash

RECOMMENDATION_TEXT = {
    "STRONG_MATCH": "强匹配",
    "MATCH": "匹配",
    "WEAK_MATCH": "弱匹配",
    "NO_MATCH": "不匹配",
}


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


def _groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """按首字母分组，保持后端给的 initial→name 顺序。"""
    ordered: list[tuple[str, list[dict]]] = []
    for row in rows:
        initial = row.get("initial") or "#"
        if not ordered or ordered[-1][0] != initial:
            ordered.append((initial, []))
        ordered[-1][1].append(row)
    return ordered


def _directory(rows: list[dict], prefix: str) -> None:
    """左窄列 A-Z 索引 + 右宽列人物卡片。"""
    groups = _groups(rows)
    letters = [letter for letter, _items in groups]

    left, right = st.columns([1, 8])
    with left:
        st.markdown('<div class="atm-letters__hint">索引</div>', unsafe_allow_html=True)
        state_key = f"letter-{prefix}"
        picked = st.session_state.get(state_key, "全部")
        if picked != "全部" and picked not in letters:
            picked = "全部"
        if st.button("全部", key=f"{prefix}-letter-ALL", width="stretch",
                     type="primary" if picked == "全部" else "secondary"):
            st.session_state[state_key] = "全部"
            st.rerun()
        for letter in letters:
            if st.button(letter, key=f"{prefix}-letter-{letter}", width="stretch",
                         type="primary" if picked == letter else "secondary"):
                st.session_state[state_key] = letter
                st.rerun()

    with right:
        shown = [group for group in groups if picked in ("全部", group[0])]
        for letter, items in shown:
            alpha(letter)
            for offset, row in enumerate(items):
                index = f"{prefix}{letter}{offset}"
                with st.container(key=f"candcard{index}"):
                    body, action = st.columns([9, 1])
                    with body:
                        contact_card(
                            row.get("name") or "未解析姓名",
                            row.get("job_title") or "未投递",
                            row.get("llm_score"),
                            row.get("match_pct"),
                            badge=row.get("employment_type") or "",
                        )
                    with action:
                        if st.button("详情", key=f"cand-go-{index}", width="stretch"):
                            st.session_state["talent_cid"] = row.get("candidate_id")
                            st.rerun()


def _render_note(api: MatchApi, candidate_id: str, note: dict) -> None:
    text = st.text_area(
        "人工备注",
        value=note.get("note") or "",
        height=140,
        placeholder="例如：沟通顺畅，安排一面；薪资预期偏高。",
    )
    left, right = st.columns([1, 2])
    with left:
        if st.button("保存备注", type="primary", width="stretch"):
            try:
                api.save_note(candidate_id, text)
            except ApiError as exc:
                st.error(exc.user_text())
            else:
                invalidate_cache()  # 详情/列表缓存里还是旧备注
                flash("talent", "备注已保存")
                st.rerun()
    with right:
        if note.get("updated_at"):
            st.caption(f"最近更新：{note['updated_at'][:19].replace('T', ' ')}（UTC）")


def _iframe(url: str, height: int = 520) -> None:
    """内嵌一个 URL：新版本用 st.iframe，老版本退回 components.v1（同语义）。"""
    if iframe := getattr(st, "iframe", None):
        iframe(url, height=height)
    else:  # pragma: no cover - 老版 Streamlit 兼容分支
        st.components.v1.iframe(url, height=height)


def _render_resume(api: MatchApi, candidate_id: str, resume: dict | None) -> None:
    if resume:
        st.caption(f'{resume.get("filename")} · {resume.get("size_bytes", 0) // 1024} KB')
        browser_base = getattr(api, "public_base_url", None) or api.base_url
        endpoint = f"{browser_base}/talent/{candidate_id}/resume"
        object_key = resume.get("object_key") or ""

        if object_key:
            # 原件在对象存储：浏览器自己跟 302 去云端，服务端不再下载/转发 PDF 字节
            # （这是上云后最重要的一条性能收益：省掉「云端→本机→浏览器」的中转带宽）
            st.caption(f"原件在云端（{resume.get('storage_backend') or 's3'}）：由浏览器直连对象存储")
            _iframe(endpoint)
            st.link_button("下载原件（云端直链）", endpoint, width="stretch")
            # 兜底预览必须点一下才加载：st.expander 的正文在服务端照样会执行，
            # 无条件放 st.pdf 就等于每次进详情都下载一遍字节，直连就白做了。
            with st.expander("预览打不开？改用后端中转预览（会占用本机带宽）", expanded=False):
                relay_key = f"resume-relay-{candidate_id}"
                if st.button("加载中转预览", key=f"{relay_key}-btn"):
                    st.session_state[relay_key] = True
                if st.session_state.get(relay_key):
                    _render_inline_pdf(api, candidate_id, resume)
            return

        # 本地 BLOB 形态：后端直接吐字节，行为与改造前一致
        _render_inline_pdf(api, candidate_id, resume)
        return

    st.info("这位候选人的原件还没入库（历史数据）。补传一次即可长期保存。")
    uploaded = st.file_uploader("补传简历 PDF", type=["pdf"], key=f"resume-upload-{candidate_id}")
    if uploaded is not None and st.button("保存原件到数据库"):
        try:
            api.upload_resume(candidate_id, uploaded.name, uploaded.getvalue())
        except ApiError as exc:
            st.error(exc.user_text())
        else:
            invalidate_cache()
            flash("talent", "原件已入库")
            st.rerun()


def _render_inline_pdf(api: MatchApi, candidate_id: str, resume: dict) -> None:
    """后端中转预览：st.pdf 拿字节，未装组件时退回 iframe。"""
    try:
        data = api.resume_bytes(candidate_id)
    except ApiError as exc:
        st.warning(exc.user_text())
        return
    shown = False
    if hasattr(st, "pdf"):
        try:
            st.pdf(data, height=520)
            shown = True
        except Exception:  # noqa: BLE001 - 未装 streamlit-pdf 时退回 iframe 预览
            shown = False
    if not shown:
        browser_base = getattr(api, "public_base_url", None) or api.base_url
        _iframe(f"{browser_base}/talent/{candidate_id}/resume")
    st.download_button(
        "下载简历 PDF",
        data,
        file_name=resume.get("filename") or "resume.pdf",
        mime="application/pdf",
        width="stretch",
    )


def _render_llm_review(detail: dict) -> None:
    score = detail.get("score") or {}
    report = detail.get("report_detail") or {}

    top = st.columns(3)
    top[0].metric("LLM 评分", _score(score.get("total_score")))
    top[1].metric("匹配度", _pct((score.get("coverage") or 0) * 100 if score.get("coverage") is not None else None))
    top[2].metric("结论", RECOMMENDATION_TEXT.get(score.get("recommendation") or "", score.get("recommendation") or "—"))

    if not report:
        st.warning("该候选人还没有正式匹配报告：先跑一次「匹配中心 → 执行匹配」，再审批出报告。")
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
                quote_text = (
                    f'证据：{short(first.get("quote"), 120)}'
                    f'（{first.get("chunk_id")} · 偏移 {first.get("start_offset")}–{first.get("end_offset")}）'
                )
            verdict_row(
                item.get("verdict"),
                str(item.get("requirement_id") or ""),
                short(item.get("requirement_text"), 110),
                f'{item.get("points", 0)} 分',
                quote_text,
            )


def _render_detail(api: MatchApi, candidate_id: str) -> None:
    if st.button("← 返回人才库", key="talent-back"):
        st.session_state.pop("talent_cid", None)
        st.rerun()

    show_flash("talent")

    try:
        detail = cached_talent_detail(api.base_url, api.timeout, candidate_id)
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
        )
        if part
    )
    tags = [
        ((detail.get("score") or {}).get("job_title") or "未投递", "info"),
        (candidate.get("employment_type") or "类型未填", "idle"),
        (candidate.get("gender") or "性别未填", "idle"),
    ]
    detail_head(candidate.get("name") or "未解析姓名", meta, tags)

    left, right = st.columns([1.55, 1])
    with left:
        section("LLM 评价")
        _render_llm_review(detail)
    with right:
        section("人工备注")
        _render_note(api, candidate_id, detail.get("note") or {})
        section("简历原件")
        _render_resume(api, candidate_id, detail.get("resume"))

    if candidate.get("skills"):
        section("技能标签")
        chips([(short(skill, 24), "info") for skill in candidate["skills"][:16]])


def render(api: MatchApi, config: WebConfig) -> None:
    candidate_id = st.session_state.get("talent_cid")
    if candidate_id:
        _render_detail(api, candidate_id)
        return

    try:
        payload = cached_talent(api.base_url, api.timeout)
    except ApiError as exc:
        st.error(exc.user_text())
        return

    rows = payload.get("candidates") or []
    page_head("人才库", f"共 {len(rows)} 人 · 左侧字母索引，卡片点「详情」看 LLM 评价与简历原件")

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

    job_titles: list[str] = []
    for row in rows:
        title = row.get("job_title") or "未投递"
        if title not in job_titles:
            job_titles.append(title)
    tabs = ["全部"] + job_titles[:5]
    tab_objects = st.tabs(tabs)
    for index, name in enumerate(tabs):
        with tab_objects[index]:
            subset = rows if name == "全部" else [row for row in rows if (row.get("job_title") or "未投递") == name]
            _directory(subset, prefix=f"tab{index}")
