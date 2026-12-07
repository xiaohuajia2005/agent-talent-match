"""展示组件：纯 HTML 片段 + Streamlit 薄封装。

约定：
- `*_html()` 只拼字符串、不依赖 streamlit，便于 pytest 直接断言；
- `render_*()` 才调用 st，且只负责把 HTML 塞进页面。
- 所有外部文本一律 `html.escape`，避免简历/JD 里的尖括号破坏布局。
"""

from __future__ import annotations

import html
from typing import Any, Iterable, Sequence

TONE_COLORS = {
    "ok": ("#ECFDF3", "#067647", "#ABEFC6"),
    "warn": ("#FFFAEB", "#B54708", "#FEDF89"),
    "err": ("#FEF3F2", "#B42318", "#FECDCA"),
    "idle": ("#F9FAFB", "#667085", "#EAECF0"),
    "info": ("#EFF8FF", "#175CD3", "#B2DDFF"),
}

CSS = """
<style>
:root {
  --atm-ink: #111827;
  --atm-muted: #6B7280;
  --atm-line: #E5E7EB;
  --atm-soft: #F9FAFB;
  --atm-accent: #2563EB;
}

.block-container { padding-top: 3.2rem; padding-bottom: 3rem; max-width: 1180px; }

h1, h2, h3, h4 { color: var(--atm-ink); letter-spacing: -0.01em; }

/* 顶栏与页脚留给产品，不显示调试入口 */
[data-testid="stToolbar"] { display: none; }
#MainMenu { visibility: hidden; }
footer { visibility: hidden; }

.atm-hero { padding: 4px 0 20px; border-bottom: 1px solid var(--atm-line); margin-bottom: 22px; }
.atm-eyebrow {
  font-size: .72rem; letter-spacing: .14em; text-transform: uppercase;
  color: #98A2B3; font-weight: 600; margin-bottom: 10px;
}
.atm-hero h1 { font-size: 2.05rem; line-height: 1.25; margin: 0 0 10px; font-weight: 700; }
.atm-hero p { color: var(--atm-muted); font-size: .96rem; line-height: 1.7; margin: 0; max-width: 900px; }

.atm-card {
  border: 1px solid var(--atm-line); border-radius: 14px; padding: 18px;
  background: #FFFFFF; height: 100%;
}
.atm-card-title {
  display: flex; align-items: center; gap: 8px;
  font-weight: 600; font-size: .95rem; color: var(--atm-ink);
}
.atm-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex: none; }
.atm-role { color: var(--atm-muted); font-size: .78rem; margin: 4px 0 12px; }
.atm-line { color: #374151; font-size: .8rem; line-height: 1.6; }

.atm-pill {
  display: inline-block; padding: 3px 10px; border-radius: 999px;
  font-size: .74rem; font-weight: 600; border: 1px solid transparent; white-space: nowrap;
}

.atm-quote {
  border-left: 3px solid #D0D5DD; padding: 8px 12px; margin: 8px 0;
  background: var(--atm-soft); border-radius: 0 8px 8px 0;
  color: #344054; font-size: .82rem; line-height: 1.65;
}

.atm-score { font-size: 2.2rem; font-weight: 700; line-height: 1; color: var(--atm-ink); }
.atm-score small { font-size: .8rem; font-weight: 500; color: var(--atm-muted); margin-left: 4px; }

.atm-section { margin: 26px 0 10px; }
.atm-section h3 { font-size: 1.05rem; margin: 0 0 4px; }
.atm-section p { color: var(--atm-muted); font-size: .82rem; margin: 0; }

.atm-hint { color: var(--atm-muted); font-size: .78rem; }

section[data-testid="stSidebar"] { border-right: 1px solid var(--atm-line); width: 272px !important; min-width: 272px; }
section[data-testid="stSidebar"] .block-container { padding-top: 1.2rem; }
section[data-testid="stSidebar"] div[role="radiogroup"] { gap: 2px; }
section[data-testid="stSidebar"] div[role="radiogroup"] > div {
  height: auto !important; min-height: 0 !important;
}
section[data-testid="stSidebar"] div[role="radiogroup"] label {
  display: block !important; height: auto !important; min-height: 26px; padding: 2px 0;
}
section[data-testid="stSidebar"] div[role="radiogroup"] label > div { height: auto !important; }
section[data-testid="stSidebar"] div[role="radiogroup"] label p {
  font-size: .8rem; line-height: 1.5; white-space: nowrap;
}

div[data-testid="stMetricValue"] { font-size: 1.45rem; }
div[data-testid="stMetricLabel"] p { font-size: .78rem; color: var(--atm-muted); }

.stButton > button { border-radius: 8px; font-weight: 500; }
.stButton > button[kind="primary"] { background: var(--atm-accent); border-color: var(--atm-accent); }

div[data-testid="stExpander"] details { border-radius: 12px; border-color: var(--atm-line); }
</style>
"""


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def pill_html(text: str, tone: str = "idle") -> str:
    bg, fg, border = TONE_COLORS.get(tone, TONE_COLORS["idle"])
    return (
        f'<span class="atm-pill" style="background:{bg};color:{fg};border-color:{border}">'
        f"{esc(text)}</span>"
    )


def page_header_html(title: str, subtitle: str, eyebrow: str = "") -> str:
    parts = ['<div class="atm-hero">']
    if eyebrow:
        parts.append(f'<div class="atm-eyebrow">{esc(eyebrow)}</div>')
    parts.append(f"<h1>{esc(title)}</h1>")
    if subtitle:
        parts.append(f"<p>{esc(subtitle)}</p>")
    parts.append("</div>")
    return "".join(parts)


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
    """候选人卡片左侧：大号分数 + 匹配标签。"""
    score_text = "—" if score is None else f"{float(score):.1f}"
    note_html = f'<div class="atm-line" style="margin-top:10px">{esc(note)}</div>' if note else ""
    return (
        '<div class="atm-card">'
        f'<div class="atm-score">{esc(score_text)}<small>/ 100</small></div>'
        f'<div style="margin-top:10px">{pill_html(label, tone)}</div>'
        f"{note_html}"
        "</div>"
    )


def quote_html(quote: str, meta: str = "") -> str:
    meta_html = f'<div class="atm-hint" style="margin-bottom:4px">{esc(meta)}</div>' if meta else ""
    return f'<div class="atm-quote">{meta_html}{esc(quote)}</div>'


def section_html(title: str, note: str = "") -> str:
    note_html = f"<p>{esc(note)}</p>" if note else ""
    return f'<div class="atm-section"><h3>{esc(title)}</h3>{note_html}</div>'


def chips_html(items: Iterable[tuple[str, str]]) -> str:
    """[(text, tone), ...] → 一行标签。"""
    return " ".join(pill_html(text, tone) for text, tone in items)


# ---------- Streamlit 薄封装 ----------
def inject_theme() -> None:
    import streamlit as st

    st.markdown(CSS, unsafe_allow_html=True)


def page_header(title: str, subtitle: str = "", eyebrow: str = "") -> None:
    import streamlit as st

    st.markdown(page_header_html(title, subtitle, eyebrow), unsafe_allow_html=True)


def status_card(title: str, role: str, ok: bool | None, lines: Sequence[str] = (), *, tone: str | None = None) -> None:
    import streamlit as st

    st.markdown(status_card_html(title, role, ok, lines, tone=tone), unsafe_allow_html=True)


def section(title: str, note: str = "") -> None:
    import streamlit as st

    st.markdown(section_html(title, note), unsafe_allow_html=True)


def quote(quote_text: str, meta: str = "") -> None:
    import streamlit as st

    st.markdown(quote_html(quote_text, meta), unsafe_allow_html=True)


def chips(items: Iterable[tuple[str, str]]) -> None:
    import streamlit as st

    st.markdown(chips_html(items), unsafe_allow_html=True)
