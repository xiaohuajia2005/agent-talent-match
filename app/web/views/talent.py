"""人才库：手机通讯录式浏览（A-Z 分组长列表 + 右侧悬浮索引）→ 人才详情（LLM 评价 / 备注 / 简历原件）。

数据全部来自后端只读接口（/talent、/talent/{id}），前端不直连数据库。

P9 重写了列表渲染：整段 HTML 一次 `st.markdown` 渲染，不再用 columns 拼卡片；
右侧索引是 `components.html` 里的小 iframe（`st.markdown` 会剥掉 onclick，iframe 里的 JS 才能
调 `scrollIntoView`），详情按钮的点击由这个 iframe 代理到页面里隐藏的 Streamlit 按钮上——
纯 `<a href="?cand=...">` 会整页刷新，登录态就丢了，所以没走那条路。
"""

from __future__ import annotations

import html as html_lib

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import invalidate as invalidate_cache
from app.web.cache import talent as cached_talent
from app.web.cache import talent_detail as cached_talent_detail
from app.web.components import (
    chips,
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


def _esc(value: object) -> str:
    return html_lib.escape(str(value or ""), quote=True)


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


# ---------------------------------------------------------------- HTML 拼装
def letter_header_html(letter: str) -> str:
    """通讯录式字母分割：浅灰底、全宽、巨大加粗，滚动时吸顶。"""
    return f'<div class="letter-header">{_esc(letter)}</div>'


def candidate_card_html(row: dict) -> str:
    """单人卡片：方形姓氏头像 + 姓名/岗位 + 匹配度进度条 + 蓝色大字匹配度 + 详情。"""
    cid = str(row.get("candidate_id") or "")
    name = row.get("name") or "未解析姓名"
    avatar = (name.strip()[:1] or "?")
    job = row.get("job_title") or "未投递"
    badge = row.get("employment_type") or ""
    badge_html = f'<span class="cand-card__tag">{_esc(badge)}</span>' if badge else ""

    try:
        pct = None if row.get("match_pct") is None else max(0.0, min(100.0, float(row["match_pct"])))
    except (TypeError, ValueError):
        pct = None
    if pct is None:
        pct_html = '<div class="cand-card__pct cand-card__pct--none">未评分</div>'
        meter_html = ""
    else:
        pct_html = f'<div class="cand-card__pct">{pct:.0f}<small>%</small></div>'
        meter_html = f'<div class="cand-card__meter"><i style="width:{pct:.0f}%"></i></div>'

    meta_bits = []
    if row.get("llm_score") is not None:
        try:
            meta_bits.append(f"LLM 评分 {float(row['llm_score']):.1f}")
        except (TypeError, ValueError):
            pass
    if row.get("note"):
        meta_bits.append("已写备注")
    meta_html = f'<div class="cand-card__meta">{" · ".join(_esc(bit) for bit in meta_bits)}</div>' if meta_bits else ""

    return (
        f'<div class="cand-card" data-cand="{_esc(cid)}">'
        f'<div class="cand-card__ava">{_esc(avatar)}</div>'
        '<div class="cand-card__main">'
        f'<div class="cand-card__line"><span class="cand-card__name">{_esc(name)}</span>{badge_html}</div>'
        f'<div class="cand-card__job">{_esc(job)}</div>'
        f"{meter_html}{meta_html}"
        "</div>"
        '<div class="cand-card__right">'
        f"{pct_html}"
        f'<a class="cand-card__cta" href="#cand-{_esc(cid)}" data-cand="{_esc(cid)}">详情</a>'
        "</div>"
        "</div>"
    )


def directory_html(groups: list[tuple[str, list[dict]]], *, prefix: str) -> str:
    """把当前筛选结果拼成一整段 HTML：字母标题 + 该组全部卡片。"""
    if not groups:
        return '<div class="cand-list cand-list--empty">没有符合条件的人。</div>'
    parts = ['<div class="cand-list">']
    for letter, items in groups:
        parts.append(f'<div id="letter-{_esc(prefix)}-{_esc(letter)}" class="letter-header">{_esc(letter)}</div>')
        parts.extend(candidate_card_html(row) for row in items)
    parts.append("</div>")
    return "".join(parts)


def index_html(letters: list[str], *, prefix: str) -> str:
    """右侧 A-Z 悬浮索引：只渲染库里存在的首字母，点击平滑滚到对应分组。"""
    if not letters:
        return ""
    buttons = "".join(
        f'<button type="button" onclick="atmGo(\'{_esc(letter)}\')">{_esc(letter)}</button>'
        for letter in letters
    )
    return f"""<style>
  html, body {{ margin: 0; padding: 0; background: transparent; overflow: hidden; }}
  body {{ font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }}
  .atm-idx {{
    display: flex; flex-direction: column; align-items: center; gap: 1px;
    padding: 6px 0; border-radius: 14px;
    background: rgba(255, 255, 255, .78); backdrop-filter: blur(8px);
    box-shadow: 0 4px 14px rgba(15, 23, 42, .08);
  }}
  .atm-idx button {{
    width: 28px; height: 24px; padding: 0; border: 0; border-radius: 8px;
    background: transparent; color: #475569; font-size: .86rem; font-weight: 700;
    line-height: 24px; cursor: pointer; transition: background .14s ease, color .14s ease;
  }}
  .atm-idx button:hover {{ background: #EFF6FF; color: #2563EB; }}
  .atm-idx button:active {{ background: #DBEAFE; }}
</style>
<div class="atm-idx">{buttons}</div>
<script>
  function atmGo(letter) {{
    var el = window.parent.document.getElementById("letter-{prefix}-" + letter);
    if (el) el.scrollIntoView({{ behavior: "smooth", block: "start" }});
  }}
  (function bindDetail() {{
    var doc = window.parent.document;
    if (doc.__atmDetailBound) return;
    doc.__atmDetailBound = true;
    doc.addEventListener("click", function (event) {{
      var link = event.target && event.target.closest ? event.target.closest("a.cand-card__cta") : null;
      if (!link) return;
      event.preventDefault();
      var cid = link.getAttribute("data-cand") || "";
      var btn = doc.querySelector(".st-key-cand-open-" + cid + " button");
      if (btn) btn.click();
    }}, true);
  }})();
</script>"""


def _render_index(letters: list[str], *, prefix: str) -> None:
    """索引是一枚 40px 宽的小 iframe，靠 CSS 钉在右侧（position: fixed）。"""
    if not letters:
        return
    import streamlit.components.v1 as components

    with st.container(key=f"talent-index-{prefix}"):
        components.html(index_html(letters, prefix=prefix), height=len(letters) * 25 + 14)


def _candidate_actions(rows: list[dict]) -> None:
    """看不见的 Streamlit 按钮：只给索引 iframe 里的 JS 点，用来打开详情。"""
    with st.container(key="cand-actions"):
        for row in rows:
            cid = str(row.get("candidate_id") or "")
            if not cid:
                continue
            if st.button("打开详情", key=f"cand-open-{cid}"):
                st.session_state["talent_cid"] = cid
                st.rerun()


def _render_list(rows: list[dict], prefix: str) -> None:
    groups = _groups(rows)
    st.markdown(directory_html(groups, prefix=prefix), unsafe_allow_html=True)
    _render_index([letter for letter, _items in groups], prefix=prefix)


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
        # 浏览器直接 GET 带不了 Authorization 头，所以地址里带 ?token=（后端专门放行这个端点）
        endpoint = api.resume_url(candidate_id)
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
        _iframe(api.resume_url(candidate_id))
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
        detail = cached_talent_detail(api.base_url, api.timeout, candidate_id, token=api.token)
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
        payload = cached_talent(api.base_url, api.timeout, token=api.token)
    except ApiError as exc:
        st.error(exc.user_text())
        return

    rows = payload.get("candidates") or []
    page_head("人才库", f"共 {len(rows)} 人 · 按姓氏首字母分组，右侧字母可直接跳转")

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

    # 详情按钮集中渲染一份（看不见），由索引 iframe 里的 JS 代点，避免整页跳转丢登录态
    _candidate_actions(rows)

    tabs = ["全部"] + job_titles[:5]
    tab_objects = st.tabs(tabs)
    for index, name in enumerate(tabs):
        with tab_objects[index]:
            subset = rows if name == "全部" else [row for row in rows if (row.get("job_title") or "未投递") == name]
            _render_list(subset, prefix=f"tab{index}")
