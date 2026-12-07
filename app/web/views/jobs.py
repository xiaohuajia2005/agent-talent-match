"""岗位管理：首页岗位列表 → 岗位 JD 二级页（参考 BOSS 直聘职位管理的行式密度）。"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.components import chips, esc, jobrow, kpis, page_head, panel_html, section
from app.web.config import WebConfig


DEGREE_TEXT = {
    "BACHELOR": "本科",
    "MASTER": "硕士",
    "DOCTOR": "博士",
    "ASSOCIATE": "大专",
}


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


def _report_count(api: MatchApi, job_id: str) -> int | None:
    try:
        listing = api.reports(job_id, limit=100)
    except ApiError:
        return None
    return len(listing.get("reports") or [])


def _render_list(api: MatchApi) -> None:
    try:
        payload = api.jobs()
    except ApiError as exc:
        st.error(exc.user_text())
        return

    jobs = payload.get("jobs") or []
    report_counts = {job.get("job_id"): _report_count(api, job.get("job_id") or "") for job in jobs}
    page_head("岗位管理", "岗位库来自向量库 jobs 集合；点开即是该岗位的 JD 二级页。")
    kpis(
        [
            (len(jobs), "在库岗位"),
            (len({j.get("city") for j in jobs if j.get("city")}), "覆盖城市"),
            (sum(count or 0 for count in report_counts.values()), "匹配报告"),
        ]
    )

    if not jobs:
        st.info("岗位库为空：去「智能匹配」录入一份 JD 并入库。")
        return

    titles = [f'{job.get("title")} · {job.get("job_id")}' for job in jobs]
    picked = st.selectbox(
        "打开岗位 JD",
        titles,
        index=None,
        placeholder="选择岗位查看 JD 详情（二级页）",
        label_visibility="collapsed",
    )
    if picked:
        st.session_state["job_view"] = jobs[titles.index(picked)]["job_id"]
        st.rerun()

    for job in jobs:
        job_id = job.get("job_id") or ""
        skills = job.get("skills") or []
        meta = " · ".join(
            part
            for part in (
                job.get("city") or "城市未填",
                _years_text(job.get("years_experience")),
                _degree_text(job.get("education") or ""),
            )
            if part
        )
        reports = report_counts.get(job_id)
        jobrow(
            job.get("title") or "未命名岗位",
            meta,
            "、".join(skills[:6]) or "未抽取到技能标签",
            [(len(skills), "技能标签"), ("—" if reports is None else reports, "匹配报告")],
            state="开放中",
        )


def _render_detail(api: MatchApi, job_id: str) -> None:
    if st.button("‹ 返回岗位列表"):
        st.session_state.pop("job_view", None)
        st.rerun()

    try:
        payload = api.job(job_id)
    except ApiError as exc:
        st.error(exc.user_text())
        return

    job = payload.get("job") or {}
    skills = job.get("skills") or []
    page_head(job.get("title") or job_id, "岗位 JD（原文来自入库简历/文本，未做二次加工）")

    chips(
        [(job.get("city") or "城市未填", "info"), (_years_text(job.get("years_experience")), "idle")]
        + [(_degree_text(job.get("education") or ""), "idle")]
        + [(skill, "ok") for skill in skills[:8]]
    )

    left, right = st.columns([2.1, 1])
    with left:
        section("JD 原文")
        text = job.get("text") or "（该岗位没有入库原文块）"
        st.markdown(panel_html("", f'<div class="atm-line" style="white-space:pre-wrap">{esc(text)}</div>'), unsafe_allow_html=True)
    with right:
        section("岗位信息")
        st.markdown(
            panel_html(
                "",
                f'<div class="atm-line">岗位 ID：{esc(job_id)}</div>'
                f'<div class="atm-line">索引时间：{esc((job.get("indexed_at") or "—")[:19])}</div>'
                f'<div class="atm-line">来源文件：{esc(job.get("source_file") or "—")}</div>',
            ),
            unsafe_allow_html=True,
        )
        if st.button("用这个 JD 开始匹配 →", type="primary"):
            st.session_state["jd_text"] = job.get("text") or ""
            st.session_state["job_id"] = job_id
            st.session_state["page"] = "智能匹配"
            st.rerun()


def render(api: MatchApi, config: WebConfig) -> None:
    job_id = st.session_state.get("job_view")
    if job_id:
        _render_detail(api, job_id)
    else:
        _render_list(api)
