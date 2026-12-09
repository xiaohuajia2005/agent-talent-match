"""岗位管理：岗位卡片列表 → 岗位 JD 二级页（无下拉框，点卡片进独立页面）。"""

from __future__ import annotations

import re

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import job as cached_job
from app.web.cache import jobs as cached_jobs
from app.web.cache import reports as cached_reports
from app.web.components import chips, esc, job_card, kpis, page_head, panel_html
from app.web.config import WebConfig

DEGREE_TEXT = {
    "BACHELOR": "本科",
    "MASTER": "硕士",
    "DOCTOR": "博士",
    "ASSOCIATE": "大专",
}

# JD 原文里偶有「15-25K」这类写法，抓到就展示，抓不到就写「薪资面议」，不编数字
_SALARY_RE = re.compile(r"(\d+(?:\.\d+)?\s*[-–~至]\s*\d+(?:\.\d+)?\s*[kK千万元](?:/月|/年)?)")


def _degree_text(raw: str) -> str:
    """Qdrant 里学历是枚举串，展示层翻译成中文；空值给「学历不限」。"""
    if not raw:
        return "学历不限"
    parts = [part.strip() for part in str(raw).replace("、", ",").split(",") if part.strip()]
    return "、".join(DEGREE_TEXT.get(part, part) for part in parts) or "学历不限"


def _years_text(value) -> str:
    if value is None:
        return "经验不限"
    try:
        return f"{float(value):.0f} 年+"
    except (TypeError, ValueError):
        return "经验不限"


def _salary_text(text: str) -> str:
    match = _SALARY_RE.search(text or "")
    return match.group(1).replace(" ", "") if match else "薪资面议"


def _report_count(api: MatchApi, job_id: str) -> int | None:
    """每个岗位的报告数（60s 缓存，避免列表页 rerun 时的 N+1 请求）。"""
    try:
        listing = cached_reports(api.base_url, api.timeout, job_id, 100, token=api.token)
    except ApiError:
        return None
    return len(listing.get("reports") or [])


def _render_list(api: MatchApi) -> None:
    try:
        payload = cached_jobs(api.base_url, api.timeout, token=api.token)
    except ApiError as exc:
        st.error(exc.user_text())
        return

    jobs = payload.get("jobs") or []
    report_counts = {job.get("job_id"): _report_count(api, job.get("job_id") or "") for job in jobs}
    page_head("岗位管理", f"共 {len(jobs)} 个在库岗位 · 点「查看 JD 详情」进入独立页面")
    kpis(
        [
            (len(jobs), "在库岗位"),
            (len({j.get("city") for j in jobs if j.get("city")}), "覆盖城市"),
            (sum(count or 0 for count in report_counts.values()), "匹配报告"),
        ]
    )

    if not jobs:
        st.info("岗位库为空：去「匹配中心 → 执行匹配」录入一份 JD 并入库。")
        return

    for index, job in enumerate(jobs):
        job_id = job.get("job_id") or ""
        skills = job.get("skills") or []
        meta = " · ".join(
            part
            for part in (
                job.get("city") or "城市未填",
                _years_text(job.get("years_experience")),
                _degree_text(job.get("education") or ""),
                f"{(report_counts.get(job_id) or 0)} 份报告",
            )
            if part
        )
        with st.container(key=f"jobcard{index}"):
            left, right = st.columns([7, 1.1])
            with left:
                job_card(
                    job.get("title") or "未命名岗位",
                    _salary_text(job.get("text") or ""),
                    meta,
                    skills[:6] or ["未抽取到技能标签"],
                    state="开放中",
                )
            with right:
                if st.button("查看 JD 详情", key=f"job-go-{index}", width="stretch"):
                    st.session_state["active_job_id"] = job_id
                    st.rerun()


def _jd_block(text: str) -> str:
    """JD 原文：压掉空行，避免 pre-wrap 把每条要求撑成一屏大缝隙。"""
    compact = re.sub(r"\n\s*\n+", "\n", (text or "").strip())
    return f'<div class="atm-line" style="white-space:pre-wrap;line-height:1.8">{esc(compact or "（该岗位没有入库原文块）")}</div>'


def _render_detail(api: MatchApi, job_id: str) -> None:
    if st.button("← 返回岗位列表", key="job-back"):
        st.session_state.pop("active_job_id", None)
        st.rerun()

    try:
        payload = cached_job(api.base_url, api.timeout, job_id, token=api.token)
    except ApiError as exc:
        st.error(exc.user_text())
        return

    job = payload.get("job") or {}
    skills = job.get("skills") or []
    text = job.get("text") or ""
    page_head(job.get("title") or job_id, f"{_salary_text(text)} · {job_id}")

    chips(
        [(job.get("city") or "城市未填", "info")]
        + [(_years_text(job.get("years_experience")), "idle")]
        + [(_degree_text(job.get("education") or ""), "idle")]
        + [(skill, "ok") for skill in skills[:8]]
    )

    left, right = st.columns([2.1, 1])
    with left:
        st.markdown(panel_html("JD 原文", _jd_block(text)), unsafe_allow_html=True)
    with right:
        st.markdown(
            panel_html(
                "岗位信息",
                f'<div class="atm-line">岗位 ID：{esc(job_id)}</div>'
                f'<div class="atm-line">索引时间：{esc((job.get("indexed_at") or "—")[:19])}</div>'
                f'<div class="atm-line">来源文件：{esc(job.get("source_file") or "—")}</div>',
            ),
            unsafe_allow_html=True,
        )
        if st.button("用这个 JD 开始匹配 →", type="primary", width="stretch"):
            st.session_state["jd_text"] = text
            st.session_state["job_id"] = job_id
            st.session_state["page"] = "匹配中心"
            st.session_state["match_tab"] = "执行匹配"
            st.rerun()


def render(api: MatchApi, config: WebConfig) -> None:
    job_id = st.session_state.get("active_job_id") or st.session_state.get("job_view")
    if job_id:
        _render_detail(api, job_id)
    else:
        _render_list(api)
