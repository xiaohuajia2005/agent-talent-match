"""展示组件：纯 HTML 片段 + Streamlit 薄封装。

约定（与 docs/frontend-style.md 对应）：
- `*_html()` 只拼字符串、不依赖 streamlit，便于 pytest 直接断言；
- `render_*()` / 同名短函数才调用 st，只负责把 HTML 塞进页面；
- 所有外部文本一律 `html.escape`；
- 样式只有一份：`assets/css/global.css`，本模块负责读取并注入，页面不得再写 <style>；
- 素材只有一处：`assets/img/`，缺失时自动走 CSS 兜底，绝不出现破图。
"""

from __future__ import annotations

import base64
import html
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSET_DIR = PROJECT_ROOT / "assets" / "img"
CSS_DIR = PROJECT_ROOT / "assets" / "css"
CSS_PATH = CSS_DIR / "global.css"
APP_CSS_PATH = CSS_DIR / "app.css"
CUSTOM_CSS_PATH = CSS_DIR / "streamlit_custom.css"

# 步骤条：顺序固定，页面只需传 key
STEPS: tuple[tuple[str, str, str], ...] = (
    ("upload", "上传", "step-icons/upload.svg"),
    ("recall", "召回", "step-icons/recall.svg"),
    ("judge", "精判", "step-icons/judge.svg"),
    ("review", "人工审批", "step-icons/review.svg"),
    ("report", "报告", "step-icons/report.svg"),
    ("eval", "评测", "step-icons/eval.svg"),
)
STEP_KEYS = tuple(key for key, _label, _icon in STEPS)

TONE_COLORS = {
    # P5-V2 蓝灰版：强调色只认科技蓝，语义色全部降饱和，不再出现米黄与亮绿
    "ok": ("#EFF6FF", "#1D4ED8", "#DBEAFE"),
    "warn": ("#FFFBEB", "#B45309", "#FDE68A"),
    "err": ("#FEF2F2", "#B91C1C", "#FECACA"),
    "idle": ("#F1F5F9", "#475569", "#E2E8F0"),
    "info": ("#EEF2FF", "#3730A3", "#E0E7FF"),
    "accent": ("#EFF6FF", "#2563EB", "#BFDBFE"),
}

# 判定 → 徽章样式
VERDICT_BADGE = {
    "MET": ("met", "MET"),
    "PARTIALLY_MET": ("partial", "PARTIALLY_MET"),
    "NOT_MET": ("notmet", "NOT_MET"),
    "UNMET": ("notmet", "UNMET"),
    "UNKNOWN": ("unknown", "UNKNOWN"),
}

# 素材缺失时的最小兜底样式：只保证可读，不追求好看
FALLBACK_CSS = """
:root { --navy:#2563EB; --crimson:#B91C1C; --paper:#F8FAFC; --white:#fff;
        --ink:#0F172A; --muted:#475569; --line:#E2E8F0; --r-md:12px; }
.stApp { background: var(--paper); }
.atm-card { background: var(--white); border: 1px solid var(--line); border-radius: var(--r-md); padding: 16px; }
.atm-hero { background: #FFFFFF; color: var(--ink); border-radius: 12px; padding: 20px; }
.atm-hero__title { font-size: 1.4rem; margin: 0 0 8px; }
.atm-hero__lead { color: var(--muted); margin: 0; }
.atm-step { display: inline-block; padding: 4px 10px; border-radius: 999px; color: #64748B; }
.atm-step--current { background: #EFF6FF; color: #1D4ED8; }
.atm-step--done { background: #F1F5F9; color: #475569; }
.atm-empty { border: 1px dashed var(--line); border-radius: var(--r-md); padding: 16px; }
.atm-badge { border: 1px solid var(--line); border-radius: 4px; padding: 2px 8px; font-size: .74rem; }
"""


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


# ---------- 素材 ----------
@lru_cache(maxsize=64)
def asset_path(name: str) -> Path:
    return ASSET_DIR / name


def asset_exists(name: str) -> bool:
    try:
        return asset_path(name).is_file()
    except OSError:
        return False


@lru_cache(maxsize=32)
def asset_data_uri(name: str) -> str:
    """素材 → data URI；文件缺失或读取失败返回空串（调用方据此走兜底）。"""
    path = asset_path(name)
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if not raw:
        return ""
    suffix = path.suffix.lower()
    mime = {
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(suffix, "application/octet-stream")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def asset_svg_inline(name: str) -> str:
    """SVG 直接内联（可被 CSS 着色），缺失返回空串。"""
    try:
        text = asset_path(name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    return text if text.lstrip().startswith("<svg") else ""


@lru_cache(maxsize=1)
def load_css() -> str:
    """三层样式合并：global（组件基线）→ app（工作台）→ streamlit_custom（硬覆盖）。"""
    parts: list[str] = []
    for path in (CSS_PATH, APP_CSS_PATH, CUSTOM_CSS_PATH):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if text.strip():
            parts.append(text)
    return "\n".join(parts) if parts else FALLBACK_CSS


# ---------- 基础片段 ----------
def pill_html(text: str, tone: str = "idle") -> str:
    bg, fg, border = TONE_COLORS.get(tone, TONE_COLORS["idle"])
    return (
        f'<span class="atm-pill" style="background:{bg};color:{fg};border-color:{border}">'
        f"{esc(text)}</span>"
    )


def chips_html(items: Iterable[tuple[str, str]]) -> str:
    """[(text, tone), ...] → 一行标签。"""
    return " ".join(pill_html(text, tone) for text, tone in items)


def badge_html(verdict: str, text: str | None = None) -> str:
    """判定徽章：MET / PARTIALLY_MET / NOT_MET / UNKNOWN，未知值退回灰态。"""
    variant, default = VERDICT_BADGE.get(str(verdict).upper(), ("unknown", str(verdict)))
    return f'<span class="atm-badge atm-badge--{variant}">{esc(text or default)}</span>'


def confidence_html(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f'<span class="atm-confidence">置信度 {number:.2f}</span>'


def verified_badge_html(verified: bool | None) -> str:
    if verified is True:
        return '<span class="atm-badge atm-badge--verified">✅ 已回查</span>'
    if verified is False:
        return '<span class="atm-badge atm-badge--unverified">⚠️ 未通过回查</span>'
    return '<span class="atm-badge atm-badge--unknown">未校验</span>'


# ---------- hero ----------
def hero_html(
    title: str,
    lead: str = "",
    eyebrow: str = "",
    meta: Sequence[tuple[str, str]] = (),
    *,
    compact: bool = False,
    hero_image: str = "hero-bg.webp",
) -> str:
    uri = asset_data_uri(hero_image) if hero_image else ""
    classes = "atm-hero" + (" atm-hero--image" if uri else "") + (" atm-hero--compact" if compact else "")
    style = f' style="--atm-hero-img:url({uri})"' if uri else ""
    parts = [f'<div class="{classes}"{style}>']
    if eyebrow:
        parts.append(f'<div class="atm-hero__eyebrow">{esc(eyebrow)}</div>')
    parts.append(f'<h1 class="atm-hero__title">{esc(title)}</h1>')
    if lead:
        parts.append(f'<p class="atm-hero__lead">{esc(lead)}</p>')
    if meta:
        parts.append('<div class="atm-hero__meta">' + chips_html(list(meta)) + "</div>")
    parts.append("</div>")
    return "".join(parts)


def page_header_html(title: str, subtitle: str = "", eyebrow: str = "") -> str:
    """兼容旧调用：无图 hero。"""
    return hero_html(title, subtitle, eyebrow, hero_image="")


# ---------- 步骤条 ----------
def step_bar_html(current: str | None, done: Iterable[str] = ()) -> str:
    """顶部固定步骤条；`current` 用朱红，`done` 里用浅蓝，其余灰。"""
    done_set = set(done)
    order = list(STEP_KEYS)
    if current in order:
        done_set |= set(order[: order.index(current)])
    parts = ['<div class="atm-steps" role="list" aria-label="演示步骤">']
    for position, (key, label, icon) in enumerate(STEPS):
        if position:
            parts.append('<span class="atm-step__sep"></span>')
        state = " atm-step--current" if key == current else (" atm-step--done" if key in done_set else "")
        parts.append(f'<span class="atm-step{state}" role="listitem">')
        svg = asset_svg_inline(icon)
        if svg:
            parts.append(svg)
        parts.append(f"<span>{esc(label)}</span></span>")
    parts.append("</div>")
    return "".join(parts)


# ---------- 分区 / 卡片 ----------
def section_html(title: str, note: str = "") -> str:
    note_html = f"<p>{esc(note)}</p>" if note else ""
    return f'<div class="atm-section"><h3>{esc(title)}</h3>{note_html}</div>'


def status_card_html(
    title: str,
    role: str,
    ok: bool | None,
    lines: Sequence[str] = (),
    *,
    tone: str | None = None,
) -> str:
    """一张状态卡：标题 + 一句话职责 + 状态点 + 可选详情行。"""
    if tone is None:
        tone = "ok" if ok is True else ("err" if ok is False else "idle")
    _bg, fg, _border = TONE_COLORS.get(tone, TONE_COLORS["idle"])
    body = "".join(f'<div class="atm-line">{esc(line)}</div>' for line in lines if line)
    return (
        '<div class="atm-card">'
        f'<div class="atm-card-title"><span class="atm-dot" style="background:{fg}"></span>{esc(title)}</div>'
        f'<div class="atm-role">{esc(role)}</div>'
        f"{body}"
        "</div>"
    )


def score_card_html(score: Any, label: str, tone: str, note: str = "") -> str:
    """候选人卡片左侧：大号分数 + 匹配标签；无分数时显示“待评”而不是 0。"""
    if score is None:
        score_block = '<div class="atm-score atm-score--pending">待评</div>'
    else:
        score_block = f'<div class="atm-score">{float(score):.1f}<small>/ 100</small></div>'
    note_html = f'<div class="atm-line" style="margin-top:10px">{esc(note)}</div>' if note else ""
    return (
        '<div class="atm-card">'
        f"{score_block}"
        f'<div style="margin-top:10px">{pill_html(label, tone)}</div>'
        f"{note_html}"
        "</div>"
    )


def quote_html(quote: str, meta: str = "", *, highlight: bool = False, warn: bool = False) -> str:
    """证据引文；`highlight=True` 时把引文包进 <mark>（点击结论后展示）。"""
    meta_html = f'<div class="atm-hint" style="margin-bottom:4px">{esc(meta)}</div>' if meta else ""
    body = f'<mark class="atm-mark">{esc(quote)}</mark>' if highlight else esc(quote)
    cls = "atm-quote atm-quote--warn" if warn else "atm-quote"
    return f'<div class="{cls}">{meta_html}{body}</div>'


def empty_state_html(kind: str, title: str, text: str, hint: str = "") -> str:
    """空态：插画 + 标题 + 说明 + 下一步。插画缺失时只留文字（不出现破图）。"""
    images = {"recall": "empty-recall.webp", "evidence": "empty-evidence.webp"}
    uri = asset_data_uri(images.get(kind, "")) if kind in images else ""
    img_html = f'<img src="{uri}" alt="" loading="lazy" />' if uri else ""
    columns = "132px 1fr" if uri else "1fr"
    hint_html = f'<div class="atm-empty__hint">{esc(hint)}</div>' if hint else ""
    return (
        f'<div class="atm-empty" style="grid-template-columns:{columns}">'
        f"{img_html}"
        "<div>"
        f'<p class="atm-empty__title">{esc(title)}</p>'
        f'<p class="atm-empty__text">{esc(text)}</p>'
        f"{hint_html}"
        "</div></div>"
    )


def quality_html(items: Iterable[dict[str, Any]]) -> str:
    """质量指标区。每项：{"label":…, "value":…, "source":…, "available":bool}。

    `available=False` 时显示“数据未接入”，不允许用假数字顶替。
    """
    cells = []
    for item in items:
        available = bool(item.get("available"))
        value = item.get("value") if available else "数据未接入"
        value_cls = "atm-quality__value" if available else "atm-quality__value atm-quality__value--missing"
        source = item.get("source") or ("数据未接入" if not available else "")
        cells.append(
            '<div class="atm-quality__item">'
            f'<div class="{value_cls}">{esc(value)}</div>'
            f'<div class="atm-quality__label">{esc(item.get("label", ""))}</div>'
            f'<div class="atm-quality__source">{esc(source)}</div>'
            "</div>"
        )
    return '<div class="atm-quality">' + "".join(cells) + "</div>"


# ---------- 界面层 v2：页头 / 指标 / 列表 / 徽标 / 悬停说明 ----------
def tip_html(label: str, tip: str) -> str:
    """带悬停说明的标签：替代正文小字，鼠标移上去才解释。"""
    return (
        f'<span class="atm-tip" data-tip="{esc(tip)}">'
        f"<span>{esc(label)}</span><i class=\"atm-tip__icon\">?</i></span>"
    )


def page_head_html(title: str, sub: str = "", actions: str = "") -> str:
    sub_html = f'<div class="atm-pagehead__sub">{esc(sub)}</div>' if sub else ""
    actions_html = f'<div class="atm-pagehead__actions">{actions}</div>' if actions else ""
    return (
        '<div class="atm-pagehead">'
        f"<div><h1>{esc(title)}</h1>{sub_html}</div>{actions_html}</div>"
    )


def kpis_html(items: Sequence[tuple[Any, str]]) -> str:
    """一行指标卡：[(值, 标签), ...]。"""
    cells = "".join(
        f'<div class="atm-kpi"><div class="atm-kpi__value">{esc(value)}</div>'
        f'<div class="atm-kpi__label">{esc(label)}</div></div>'
        for value, label in items
    )
    return f'<div class="atm-kpis">{cells}</div>'


def score_chip_html(value: Any) -> str:
    """分数徽标：>=80 绿、60~80 橙、<60 红、无分数灰。"""
    if value is None or value == "":
        return '<span class="atm-score-chip atm-score-chip--none">待评</span>'
    try:
        number = float(value)
    except (TypeError, ValueError):
        return '<span class="atm-score-chip atm-score-chip--none">待评</span>'
    tier = "high" if number >= 80 else ("mid" if number >= 60 else "low")
    return f'<span class="atm-score-chip atm-score-chip--{tier}">{number:.1f}</span>'


def jobrow_html(
    title: str,
    meta: str,
    skills: str,
    stats: Sequence[tuple[Any, str]],
    state: str = "开放中",
) -> str:
    """岗位列表单行：左侧标题 + 元信息，右侧三列统计与状态。"""
    stat_html = "".join(
        f'<div class="atm-jobrow__stat"><b>{esc(value)}</b><span>{esc(label)}</span></div>'
        for value, label in stats
    )
    return (
        '<div class="atm-jobrow">'
        "<div>"
        f'<div class="atm-jobrow__title">{esc(title)}</div>'
        f'<div class="atm-jobrow__meta">{esc(meta)}</div>'
        f'<div class="atm-jobrow__skills">{esc(skills)}</div>'
        "</div>"
        f"{stat_html}"
        f'<div class="atm-jobrow__state">{esc(state)}</div>'
        "</div>"
    )


def detail_head_html(
    name: str,
    meta: str,
    tags: Iterable[tuple[str, str]] = (),
    right: str = "",
) -> str:
    tags_html = f'<div class="atm-detail-head__tags">{chips_html(list(tags))}</div>' if tags else ""
    return (
        '<div class="atm-detail-head">'
        f'<div><div class="atm-detail-head__name">{esc(name)}</div>'
        f'<div class="atm-detail-head__meta">{esc(meta)}</div>{tags_html}</div>'
        f"<div>{right}</div>"
        "</div>"
    )


def verdict_row_html(verdict: str, requirement_id: str, text: str, points: Any = None, quote: str = "") -> str:
    points_html = f'<div class="atm-verdict-row__points">{esc(points)}</div>' if points is not None else "<div></div>"
    quote_html_part = f'<div class="atm-verdict-row__quote">{esc(quote)}</div>' if quote else ""
    return (
        '<div class="atm-verdict-row">'
        f"<div>{badge_html(verdict)}</div>"
        f'<div><div class="atm-verdict-row__quote">{esc(text)}</div>'
        f'<div class="atm-verdict-row__req">{esc(requirement_id)}</div>{quote_html_part}</div>'
        f"{points_html}"
        "</div>"
    )


def panel_html(title: str, body: str) -> str:
    """白底面板：标题 + 任意 HTML 正文。"""
    title_html = f'<div class="atm-panel__title">{esc(title)}</div>' if title else ""
    return f'<div class="atm-panel">{title_html}{body}</div>'


# ---------- 界面层 v3：岗位卡片 / 通讯录卡片 ----------


def job_card_html(title: str, salary: str, meta: str, tags: Iterable[str] = (), state: str = "开放中") -> str:
    """岗位卡片：岗位名大字 + 薪资蓝字 + 浅灰元信息 + 浅蓝技能标签。"""
    tag_html = "".join(f'<span class="atm-tag">{esc(tag)}</span>' for tag in tags)
    state_html = f'<span class="atm-tag atm-tag--ghost">{esc(state)}</span>'
    salary_html = f'<span class="atm-jobcard__salary">{esc(salary)}</span>' if salary else ""
    return (
        '<div class="atm-jobcard">'
        f'<div class="atm-jobcard__head"><span class="atm-jobcard__title">{esc(title)}</span>'
        f"{salary_html}{state_html}</div>"
        f'<div class="atm-jobcard__meta">{esc(meta)}</div>'
        f'<div class="atm-jobcard__tags">{tag_html}</div>'
        "</div>"
    )


def contact_card_html(
    name: str,
    job_title: str,
    score: Any = None,
    match_pct: Any = None,
    badge: str = "",
) -> str:
    """通讯录人物卡片：圆形首字母头像 + 姓名/岗位 + 匹配度进度条 + 右侧大字 LLM 评分。"""
    label = (name or "?").strip()[:1] or "?"
    if score is None:
        score_html = '<b class="is-none">未评分</b><span>LLM 评分</span>'
    else:
        try:
            score_html = f"<b>{float(score):.1f}</b><span>LLM 评分</span>"
        except (TypeError, ValueError):
            score_html = '<b class="is-none">未评分</b><span>LLM 评分</span>'
    if match_pct is None:
        bar_html = ""
        pct_html = '<div class="atm-contact__pct">匹配度 —</div>'
    else:
        try:
            pct = max(0.0, min(100.0, float(match_pct)))
        except (TypeError, ValueError):
            pct = 0.0
        bar_html = f'<div class="atm-contact__bar"><i style="width:{pct:.0f}%"></i></div>'
        pct_html = f'<div class="atm-contact__pct">匹配度 {pct:.0f}%</div>'
    badge_html_part = f'<span class="atm-tag atm-tag--ghost">{esc(badge)}</span>' if badge else ""
    return (
        '<div class="atm-contact">'
        f'<div class="atm-contact__ava">{esc(label)}</div>'
        '<div class="atm-contact__body">'
        f'<div class="atm-contact__name">{esc(name or "未解析姓名")}{badge_html_part}</div>'
        f'<div class="atm-contact__job">{esc(job_title or "未投递")}</div>'
        f"{bar_html}{pct_html}"
        "</div>"
        f'<div class="atm-contact__score">{score_html}</div>'
        "</div>"
    )


def alpha_html(letter: str) -> str:
    """通讯录式分组分割线：巨大的浅灰字母。"""
    return f'<div class="atm-alpha">{esc(letter)}</div>'


# ---------- Streamlit 薄封装 ----------
def page_head(title: str, sub: str = "", actions: str = "") -> None:
    import streamlit as st

    st.markdown(page_head_html(title, sub, actions), unsafe_allow_html=True)


def kpis(items: Sequence[tuple[Any, str]]) -> None:
    import streamlit as st

    st.markdown(kpis_html(items), unsafe_allow_html=True)


def jobrow(title: str, meta: str, skills: str, stats: Sequence[tuple[Any, str]], state: str = "开放中") -> None:
    import streamlit as st

    st.markdown(jobrow_html(title, meta, skills, stats, state), unsafe_allow_html=True)


def detail_head(name: str, meta: str, tags: Iterable[tuple[str, str]] = (), right: str = "") -> None:
    import streamlit as st

    st.markdown(detail_head_html(name, meta, tags, right), unsafe_allow_html=True)


def verdict_row(verdict: str, requirement_id: str, text: str, points: Any = None, quote: str = "") -> None:
    import streamlit as st

    st.markdown(verdict_row_html(verdict, requirement_id, text, points, quote), unsafe_allow_html=True)


def inject_theme(extra_css: str = "") -> None:
    """注入全局样式 + 素材变量（hero 图 / 分区装饰）。只此一处。

    `extra_css` 给入口按状态追加的覆盖层用（例如未登录时整块隐藏侧栏）。
    """
    import streamlit as st

    css = load_css()
    accent = asset_data_uri("section-accent.svg")
    hero = asset_data_uri("hero-bg.webp")
    root = ":root{"
    if accent:
        root += f"--atm-section-accent:url('{accent}');"
    if hero:
        root += f"--atm-hero-img:url('{hero}');"
    root += "}"
    st.markdown(f"<style>{root}\n{css}\n{extra_css}</style>", unsafe_allow_html=True)


def hero(title: str, lead: str = "", eyebrow: str = "", meta: Sequence[tuple[str, str]] = (), *, compact: bool = False) -> None:
    import streamlit as st

    st.markdown(hero_html(title, lead, eyebrow, meta, compact=compact), unsafe_allow_html=True)


def page_header(title: str, subtitle: str = "", eyebrow: str = "") -> None:
    import streamlit as st

    st.markdown(page_header_html(title, subtitle, eyebrow), unsafe_allow_html=True)


def step_bar(current: str | None, done: Iterable[str] = ()) -> None:
    import streamlit as st

    st.markdown(step_bar_html(current, done), unsafe_allow_html=True)


def page(title: str, lead: str = "", eyebrow: str = "", *, step: str | None = None,
         done: Iterable[str] = (), meta: Sequence[tuple[str, str]] = (), compact: bool = True) -> None:
    """每页统一骨架：hero + 步骤条。"""
    hero(title, lead, eyebrow, meta, compact=compact)
    step_bar(step, done)


def section(title: str, note: str = "") -> None:
    import streamlit as st

    st.markdown(section_html(title, note), unsafe_allow_html=True)


def status_card(title: str, role: str, ok: bool | None, lines: Sequence[str] = (), *, tone: str | None = None) -> None:
    import streamlit as st

    st.markdown(status_card_html(title, role, ok, lines, tone=tone), unsafe_allow_html=True)


def quote(quote_text: str, meta: str = "", *, highlight: bool = False, warn: bool = False) -> None:
    import streamlit as st

    st.markdown(quote_html(quote_text, meta, highlight=highlight, warn=warn), unsafe_allow_html=True)


def chips(items: Iterable[tuple[str, str]]) -> None:
    import streamlit as st

    st.markdown(chips_html(items), unsafe_allow_html=True)


def empty_state(kind: str, title: str, text: str, hint: str = "") -> None:
    import streamlit as st

    st.markdown(empty_state_html(kind, title, text, hint), unsafe_allow_html=True)


def quality(items: Iterable[dict[str, Any]]) -> None:
    import streamlit as st

    st.markdown(quality_html(items), unsafe_allow_html=True)


def job_card(title: str, salary: str, meta: str, tags: Iterable[str] = (), state: str = "开放中") -> None:
    import streamlit as st

    st.markdown(job_card_html(title, salary, meta, tags, state), unsafe_allow_html=True)


def contact_card(
    name: str,
    job_title: str,
    score: Any = None,
    match_pct: Any = None,
    badge: str = "",
) -> None:
    import streamlit as st

    st.markdown(contact_card_html(name, job_title, score, match_pct, badge), unsafe_allow_html=True)


def alpha(letter: str) -> None:
    import streamlit as st

    st.markdown(alpha_html(letter), unsafe_allow_html=True)