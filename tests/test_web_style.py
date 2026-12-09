"""前端视觉补丁的回归测试：不依赖 Streamlit 运行时，也不打任何外部服务。

覆盖四件事：
1) 设计令牌与主题配置落在文件里（色板/字体/步骤条/徽章）；
2) 素材存在且体积合规（webp < 200KB，六个步骤图标齐全）；
3) 组件纯函数行为：步骤条高亮、徽章映射、`<mark>` 高亮、空态兜底；
4) 质量指标只认「有出处的数据」，缺数据时标记「数据未接入」。
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from app.web import components, quality
from app.web.views import talent

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ---------- 1. 设计规范落地 ----------
def test_global_css_keeps_component_selectors() -> None:
    css = (PROJECT_ROOT / "assets" / "css" / "global.css").read_text(encoding="utf-8")
    for selector in (".atm-hero", ".atm-steps", ".atm-card", ".atm-badge--met", ".atm-empty", ".atm-quality"):
        assert selector in css, f"缺少组件样式 {selector}"
    assert "mark" in css and "atm-mark" in css
    assert "--r-md: 10px" in css


def test_app_css_declares_light_gray_theme() -> None:
    """P5-V2：极浅冷灰底 + 科技蓝主色 + 深蓝灰文字，不再出现米黄与宋体。"""
    css = (PROJECT_ROOT / "assets" / "css" / "app.css").read_text(encoding="utf-8")
    for token in ("#F8FAFC", "#2563EB", "#0F172A", "Microsoft YaHei", "微软雅黑"):
        assert token in css, f"缺少设计令牌 {token}"
    for selector in (".atm-pagehead", ".atm-kpi", ".atm-jobrow", ".atm-table", ".atm-panel", ".atm-tip"):
        assert selector in css, f"缺少组件样式 {selector}"
    # 旧 token 必须被重映射，避免米黄从老组件漏出来
    assert "--paper: var(--bg)" in css and "--navy: var(--primary)" in css
    assert "font-family: var(--font-sans) !important" in css


def test_custom_css_flattens_streamlit_chrome() -> None:
    """硬覆盖层：去掉原生装饰条、容器卡片化、侧栏菜单与卡片一律科技蓝。"""
    css = (PROJECT_ROOT / "assets" / "css" / "streamlit_custom.css").read_text(encoding="utf-8")
    assert '[data-testid="stDecoration"] { display: none !important; }' in css
    assert "#F8FAFC" in css and "#2563EB" in css and "#0F172A" in css
    for selector in (
        '[data-testid="stExpander"] details',
        ".job-card",
        ".job-card__cta",
        '[class*="st-key-talent-index-"]',
        ".atm-nav__item--on",
        ".letter-header",
        ".cand-card__ava",
        ".cand-card__meter i",
        ".atm-side-foot__dot",
    ):
        assert selector in css, f"缺少样式 {selector}"
    # 卡片必须有圆角 + 柔和阴影 + hover 变蓝边
    assert "border-radius: var(--v2-r)" in css
    assert "--v2-shadow:" in css and "box-shadow: var(--v2-shadow-hover)" in css
    assert ".atm-section h3::before { display: none !important; }" in css


def test_app_css_provides_tooltip_and_sidebar_hover() -> None:
    """说明文字走悬停气泡；侧栏收起后留热区可再次展开。"""
    css = (PROJECT_ROOT / "assets" / "css" / "app.css").read_text(encoding="utf-8")
    assert ".atm-tip[data-tip]::after" in css
    assert ".atm-tip:hover::after" in css
    # Streamlit 1.68 用 data-collapsed 标记收起态；旧版的 aria-expanded 也保留兜底
    assert 'section[data-testid="stSidebar"][data-collapsed="true"]:hover' in css
    assert 'section[data-testid="stSidebar"][aria-expanded="false"]:hover' in css
    assert ".atm-side-hot" in css and ":has(.atm-side-hot:hover)" in css


def test_theme_css_order_puts_app_css_last() -> None:
    """三层样式顺序：global → app → streamlit_custom，覆盖才生效。"""
    css = components.load_css()
    assert css.index("--bg: #F8FAFC") > css.index("--paper")
    assert "Microsoft YaHei" in css
    assert css.index('[data-testid="stDecoration"]') > css.index("--bg: #F8FAFC")


def test_streamlit_theme_config_matches_palette() -> None:
    config = tomllib.loads((PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    theme = config["theme"]
    assert theme["primaryColor"] == "#2563EB"
    assert theme["backgroundColor"] == "#F8FAFC"
    assert theme["secondaryBackgroundColor"] == "#FFFFFF"
    assert theme["textColor"] == "#0F172A"


def test_sidebar_nav_has_icons_and_hover_tips() -> None:
    """侧栏菜单：图标是 SVG mask，悬停说明挂在 .st-key-nav-* 上，选中态用 primary 蓝底。

    P8 起多了「账号管理」（仅 admin）与「退出登录」两项，同样要图标和悬停说明，
    否则 `::before` 会落成一个实心方块、`::after` 会弹出空白气泡。
    """
    css = (PROJECT_ROOT / "assets" / "css" / "streamlit_custom.css").read_text(encoding="utf-8")
    keys = ("jobs", "talent", "resume", "match", "settings", "accounts", "profile", "logout")
    for key in keys:
        assert f'.st-key-nav-{key} button::before' in css, f"缺少 {key} 图标规则"
        assert f'.st-key-nav-{key} button:hover::after' in css, f"缺少 {key} 悬停说明"
    assert css.count("data:image/svg+xml,") == len(keys) * 2, "每个图标 ×（-webkit-mask-image + mask-image）"
    assert '.st-key-nav-jobs button:hover::after { content: "管理录入的岗位JD' in css
    assert 'button[kind="primary"]' in css and "#2563EB" in css


def test_job_card_is_flex_block_with_wrapping_tags() -> None:
    """岗位卡片：左右 Flex 分区、标签有独立容器、CTA 带 data-click-key（不靠 onclick）。"""
    markup = components.job_card_html(
        "高级后端工程师（AI 应用方向）",
        "15-25K",
        "杭州 · 3 年+ · 本科 · 2 份报告",
        ["FastAPI", "Python", "Qdrant", "向量数据库"],
        "开放中",
        job_id="job-1",
        cta_key="job-open-0",
    )
    assert markup.startswith('<div class="job-card" data-job="job-1">')
    assert '<div class="job-card__main">' in markup and '<div class="job-card__side">' in markup
    assert '<div class="job-card__tags">' in markup
    assert markup.count('class="job-card__tag"') == 4
    assert '<span class="job-card__salary">15-25K</span>' in markup
    assert 'class="job-card__state">开放中' in markup
    assert 'data-click-key="job-open-0"' in markup and "查看 JD 详情" in markup
    assert "atm-jobcard" not in markup


def test_click_proxy_targets_hidden_streamlit_button() -> None:
    """代理脚本按 data-click-key 找 .st-key-{key} button，并阻止默认跳转。"""
    script = components.click_proxy_html("a.job-card__cta", token="jobs")
    assert "window.parent.document" in script
    assert 'closest(\'a.job-card__cta\')' in script
    assert '".st-key-" + key + " button"' in script
    assert "preventDefault" in script
    assert "__atmProxy_jobs" in script


def _cand(cid: str, name: str, initial: str, match_pct=None, llm_score=None, job="高级后端工程师") -> dict:
    return {
        "candidate_id": cid,
        "name": name,
        "initial": initial,
        "job_title": job,
        "match_pct": match_pct,
        "llm_score": llm_score,
        "employment_type": "社招",
    }


def test_candidate_card_html_uses_square_avatar_and_blue_pct() -> None:
    """卡片：方形姓氏头像（不再是按钮）、姓名+岗位、蓝色大字匹配度、详情链接。"""
    markup = talent.candidate_card_html(_cand("cand-1", "张伟", "Z", 100.0, 96.0))
    assert '<div class="cand-card__ava">张</div>' in markup
    assert '<div class="cand-card__pct">100<small>%</small></div>' in markup
    assert '<i style="width:100%"></i>' in markup
    assert 'class="cand-card__name">张伟' in markup
    assert "高级后端工程师" in markup and "LLM 评分 96.0" in markup
    assert 'data-cand="cand-1"' in markup and "详情" in markup
    # 不再出现旧通讯录类名与 Streamlit 组件痕迹
    assert "atm-contact" not in markup and "stButton" not in markup


def test_candidate_card_handles_unscored_candidate() -> None:
    blank = talent.candidate_card_html(_cand("cand-2", "王强", "W", None, None, job=None))
    assert "cand-card__pct--none" in blank
    assert "cand-card__meter" not in blank, "没有匹配度时不该画进度条"
    assert "未投递" in blank


def test_letter_header_and_directory_grouping() -> None:
    """整段列表一次拼好：每组的字母标题带锚点 id，组内是卡片。"""
    assert talent.letter_header_html("L") == '<div class="letter-header">L</div>'

    rows = [
        _cand("cand-1", "李娜", "L", 52.0, 94.24),
        _cand("cand-3", "李雷", "L", 61.0, 88.0),
        _cand("cand-2", "张伟", "Z", 100.0, 96.0),
    ]
    html = talent.directory_html(talent._groups(rows), prefix="tab0")
    assert html.startswith('<div class="cand-list">') and html.endswith("</div>")
    assert html.count('class="letter-header"') == 2
    assert 'id="letter-tab0-L"' in html and 'id="letter-tab0-Z"' in html
    assert html.index('id="letter-tab0-L"') < html.index("李娜") < html.index("李雷") < html.index('id="letter-tab0-Z"')
    assert html.count('class="cand-card"') == 3
    assert talent.directory_html([], prefix="tab0").count("cand-list--empty") == 1


def test_index_html_only_lists_present_letters_and_scrolls() -> None:
    """右侧索引只渲染库里有的首字母，点击走 scrollIntoView 平滑滚动。"""
    html = talent.index_html(["L", "Z"], prefix="tab0")
    assert html.count("<button") == 2 and ">L<" in html and ">Z<" in html
    assert "atmGo('L')" in html and "atmGo('Z')" in html
    assert 'getElementById("letter-tab0-" + letter)' in html
    assert '{ behavior: "smooth", block: "start" }' in html
    assert talent.index_html([], prefix="tab0") == ""


# ---------- 2. 素材 ----------
def test_required_assets_exist_and_are_light() -> None:
    img_dir = PROJECT_ROOT / "assets" / "img"
    for name in ("hero-bg.webp", "empty-recall.webp", "empty-evidence.webp"):
        path = img_dir / name
        assert path.is_file(), f"缺少素材 {name}"
        assert path.stat().st_size < 200 * 1024, f"{name} 超过 200KB"
    for name in ("section-accent.svg", "pattern-dots.svg"):
        assert (img_dir / name).is_file(), f"缺少矢量素材 {name}"
    icons = sorted((img_dir / "step-icons").glob("*.svg"))
    assert len(icons) == len(components.STEPS) == 6
    for icon in icons:
        assert "<svg" in icon.read_text(encoding="utf-8")


# ---------- 3. 组件行为 ----------
def test_step_bar_marks_current_and_done() -> None:
    markup = components.step_bar_html("judge", ["upload"])
    assert markup.count("atm-step--current") == 1
    assert markup.count("atm-step--done") == 2  # upload 显式传入 + recall 自动补齐
    assert "精判" in markup and "人工审批" in markup
    assert markup.count("<svg") == 6


def test_badge_and_verified_mapping() -> None:
    assert "atm-badge--met" in components.badge_html("MET")
    assert "atm-badge--partial" in components.badge_html("PARTIALLY_MET")
    assert "atm-badge--notmet" in components.badge_html("NOT_MET")
    assert "atm-badge--unknown" in components.badge_html("SOMETHING_NEW")
    assert "atm-badge--unverified" in components.verified_badge_html(False)
    assert "atm-badge--verified" in components.verified_badge_html(True)


def test_quote_highlight_uses_mark() -> None:
    plain = components.quote_html("负责 Qdrant 多路召回", "c1 · 偏移 1–9")
    highlighted = components.quote_html("负责 Qdrant 多路召回", "c1", highlight=True)
    assert "<mark" not in plain
    assert "<mark" in highlighted and "atm-quote" in highlighted
    assert 'atm-quote atm-quote--warn' in components.quote_html("x", warn=True)


def test_empty_state_falls_back_when_asset_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(components, "ASSET_DIR", tmp_path)
    components.asset_data_uri.cache_clear()
    components.asset_path.cache_clear()
    try:
        markup = components.empty_state_html("recall", "还没有召回结果", "说明", "下一步")
        assert "<img" not in markup, "素材缺失时不应渲染 img，避免破图"
        assert "grid-template-columns:1fr" in markup
        assert "还没有召回结果" in markup and "下一步" in markup
    finally:
        components.asset_data_uri.cache_clear()
        components.asset_path.cache_clear()


def test_empty_state_embeds_asset_when_present() -> None:
    components.asset_data_uri.cache_clear()
    markup = components.empty_state_html("recall", "t", "d", "h")
    assert 'loading="lazy"' in markup
    assert "data:image/webp;base64," in markup


def test_hero_html_keeps_text_out_of_image() -> None:
    markup = components.hero_html("标题", "一句话说明", "EYEBROW", [("标签", "info")])
    assert 'class="atm-hero atm-hero--image' in markup
    assert "<style" not in markup
    assert "标题" in markup and "EYEBROW" in markup


# ---------- 4. 质量指标 ----------
def _empty_reports(tmp_path: Path) -> Path:
    directory = tmp_path / "reports"
    directory.mkdir()
    return directory


def test_quality_snapshot_flags_missing_data(tmp_path: Path) -> None:
    items = quality.quality_snapshot(None, None, reports_dir=_empty_reports(tmp_path))
    assert len(items) == 4
    assert all(item["available"] is False for item in items)
    assert all(item["value"] is None for item in items)
    assert any("数据未接入" in item["source"] for item in items)


def test_quality_snapshot_from_session_payload(tmp_path: Path) -> None:
    session = {
        "draft": {
            "candidates": [
                {
                    "candidate_id": "cand-1",
                    "requirement_verdicts": [
                        {
                            "requirement_id": "req-001",
                            "verdict": "MET",
                            "evidences": [
                                {"chunk_id": "c-a", "start_offset": 1, "verified": True},
                                {"chunk_id": "c-b", "start_offset": 9, "verified": False},
                            ],
                        }
                    ],
                }
            ]
        }
    }
    items = {item["key"]: item for item in quality.quality_snapshot(session, None, reports_dir=_empty_reports(tmp_path))}
    assert items["evidence_pass_rate"]["available"] is True
    assert items["evidence_pass_rate"]["value"] == "50.0%"
    assert "当前会话" in items["evidence_pass_rate"]["source"]
    assert items["verified_distribution"]["value"] == "1 / 1"
    # 后端没有的指标永远保持"未接入"
    assert items["verdict_accuracy"]["available"] is False
    assert items["avg_latency"]["available"] is False


def test_quality_snapshot_reads_live_metrics(tmp_path: Path) -> None:
    directory = _empty_reports(tmp_path)
    (directory / "live_metrics_20260101T000000Z.json").write_text(
        json.dumps(
            {
                "evidence_hit_rate": 0.9412,
                "counts": {"evidences": 17, "verified_evidences": 16},
                "unknown_ratio": 0.1,
            }
        ),
        encoding="utf-8",
    )
    items = {item["key"]: item for item in quality.quality_snapshot(None, None, reports_dir=directory)}
    assert items["evidence_pass_rate"]["value"] == "94.1%"
    assert "live_metrics_20260101T000000Z.json" in items["evidence_pass_rate"]["source"]
    assert items["verified_distribution"]["value"] == "16 / 1"


@pytest.mark.parametrize("verdict", ["MET", "PARTIALLY_MET", "NOT_MET", "UNKNOWN"])
def test_verdict_badges_cover_backend_values(verdict: str) -> None:
    assert components.badge_html(verdict).startswith('<span class="atm-badge atm-badge--')
