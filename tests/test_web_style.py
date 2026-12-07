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

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ---------- 1. 设计规范落地 ----------
def test_global_css_declares_design_tokens() -> None:
    css = (PROJECT_ROOT / "assets" / "css" / "global.css").read_text(encoding="utf-8")
    for token in ("#0B3D91", "#C8102E", "#F6F2E9", "Noto Serif SC", "Noto Sans SC"):
        assert token in css, f"缺少设计令牌 {token}"
    for selector in (".atm-hero", ".atm-steps", ".atm-card", ".atm-badge--met", ".atm-empty", ".atm-quality"):
        assert selector in css, f"缺少组件样式 {selector}"
    assert "mark" in css and "atm-mark" in css
    assert "--r-md: 10px" in css and "--r-lg: 16px" in css


def test_streamlit_theme_config_matches_palette() -> None:
    config = tomllib.loads((PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    theme = config["theme"]
    assert theme["primaryColor"] == "#0B3D91"
    assert theme["backgroundColor"] == "#F6F2E9"
    assert theme["secondaryBackgroundColor"] == "#FFFFFF"
    assert theme["textColor"] == "#14213D"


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
