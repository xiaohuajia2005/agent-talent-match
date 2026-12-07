"""展示层纯函数：把后端契约字段翻成表格行 / 文案。

刻意不 import streamlit：既能被 pytest 直接覆盖，也能在脚本里复用。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VERDICT_META: dict[str, dict[str, str]] = {
    "MET": {"label": "满足", "icon": "✅", "color": "#1a7f37"},
    "PARTIALLY_MET": {"label": "部分满足", "icon": "🟡", "color": "#9a6700"},
    "UNMET": {"label": "不满足", "icon": "⛔", "color": "#cf222e"},
    "UNKNOWN": {"label": "证据不足", "icon": "⚪", "color": "#6e7781"},
}

RECOMMENDATION_META: dict[str, dict[str, str]] = {
    "STRONG_MATCH": {"label": "强匹配", "icon": "🟢", "band": "MATCH"},
    "MATCH": {"label": "匹配", "icon": "🟢", "band": "MATCH"},
    "WEAK_MATCH": {"label": "弱匹配", "icon": "🟡", "band": "PARTIAL"},
    "NO_MATCH": {"label": "不匹配", "icon": "🔴", "band": "LOW"},
    "INSUFFICIENT_EVIDENCE": {"label": "证据不足", "icon": "⚪", "band": "LOW"},
}

SESSION_STATUS_META: dict[str, str] = {
    "AWAITING_REVIEW": "⏳ 等待人工审批",
    "FINALIZED": "✅ 已定稿",
    "NEEDS_MANUAL_CHECK": "🟡 需人工复核",
    "DRAFT": "📝 草稿",
}

DRAFT_STATUS_META: dict[str, str] = {
    "DRAFT": "📝 草稿（未审批）",
    "FINALIZED": "✅ 已定稿",
    "NEEDS_MANUAL_CHECK": "🟡 需人工复核",
}


def verdict_label(verdict: str) -> str:
    meta = VERDICT_META.get(verdict)
    return f"{meta['icon']} {meta['label']}" if meta else verdict


def recommendation_label(reco: str) -> str:
    meta = RECOMMENDATION_META.get(reco)
    return f"{meta['icon']} {meta['label']}（{reco}）" if meta else reco


def score_band(score: float | None) -> str:
    """与 live_metrics 的粗档保持同一口径：>=85 MATCH，>=60 PARTIAL，其余 LOW。"""
    if score is None:
        return "UNKNOWN"
    if score >= 85:
        return "MATCH"
    if score >= 60:
        return "PARTIAL"
    return "LOW"


def fmt_score(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_ratio(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.0%}"
    except (TypeError, ValueError):
        return str(value)


def short(text: Any, limit: int = 120) -> str:
    s = "" if text is None else str(text)
    s = s.replace("\n", " ").strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def safe_json(data: Any, limit: int = 4000) -> str:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    return text if len(text) <= limit else text[:limit] + "\n…（已截断）"


# ---------- 召回 ----------
def recall_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in payload.get("candidates") or []:
        info = item.get("payload") or {}
        scores = item.get("vector_scores") or {}
        rows.append(
            {
                "排名": item.get("rank"),
                "候选人": item.get("candidate_id"),
                "城市": info.get("city") or "—",
                "年限": info.get("years_experience"),
                "学历": "/".join(info.get("education_degrees") or []) or "—",
                "技能（前 4）": "、".join((info.get("skill_names") or [])[:4]) or "—",
                "RRF": round(float(item.get("rrf_score") or 0.0), 5),
                "命中通道": item.get("vectors_matched"),
                "各通道相似度": " | ".join(f"{k}={v:.3f}" for k, v in scores.items()),
            }
        )
    return rows


def recall_filter_line(payload: dict[str, Any]) -> str:
    flt = payload.get("filter") or {}
    parts = []
    if flt.get("cities"):
        parts.append("城市=" + "/".join(flt["cities"]))
    if flt.get("min_years") is not None:
        parts.append(f"年限≥{flt['min_years']}")
    if flt.get("degrees"):
        parts.append("学历=" + "/".join(flt["degrees"]))
    if flt.get("must_have_skills"):
        parts.append("必备技能=" + "/".join(flt["must_have_skills"]))
    pushed = "（Qdrant Filter 层下推）" if flt.get("pushed_down") else ""
    return ("；".join(parts) or "无硬过滤") + pushed


# ---------- 草稿（HITL） ----------
def draft_candidate_rows(draft: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for cand in draft.get("candidates") or []:
        counts = cand.get("verdict_counts") or {}
        rows.append(
            {
                "候选人": cand.get("candidate_id"),
                "满足": counts.get("MET", 0),
                "部分满足": counts.get("PARTIALLY_MET", 0),
                "不满足": counts.get("UNMET", 0),
                "证据不足": counts.get("UNKNOWN", 0),
                "需人工复核": "是" if cand.get("needs_manual_check") else "否",
                "摘要": short(cand.get("summary"), 32),
            }
        )
    return rows


def requirement_label_map(job: dict[str, Any] | None) -> dict[str, str]:
    """requirement_id → 原文（draft 只带 id，正文要用 job 补）。"""
    mapping: dict[str, str] = {}
    for req in (job or {}).get("requirements") or []:
        if isinstance(req, dict) and req.get("requirement_id"):
            mapping[req["requirement_id"]] = req.get("text") or ""
    return mapping


def requirement_texts_from_report(report: dict[str, Any] | None) -> dict[str, str]:
    """从正式报告里回收 requirement_id → 原文，用于「按 ID 加载历史会话」时补正文。"""
    texts: dict[str, str] = {}
    for cand in (report or {}).get("candidates") or []:
        for item in cand.get("requirement_scores") or []:
            requirement_id = item.get("requirement_id")
            text = item.get("requirement_text")
            if requirement_id and text:
                texts.setdefault(requirement_id, text)
    return texts


def verdict_rows(
    draft_candidate: dict[str, Any],
    requirement_texts: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    requirement_texts = requirement_texts or {}
    rows = []
    for item in draft_candidate.get("requirement_verdicts") or []:
        evidences = item.get("evidences") or []
        rows.append(
            {
                "要求": item.get("requirement_id"),
                "要求原文": short(requirement_texts.get(item.get("requirement_id"), "（未随请求带 job，正文不可用）"), 26),
                "判定": verdict_label(item.get("verdict")),
                "理由": short(item.get("rationale"), 20),
                "证据数": len(evidences),
                "已验证": sum(1 for e in evidences if e.get("verified")),
            }
        )
    return rows


def evidence_rows(verdict: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for ev in verdict.get("evidences") or []:
        rows.append(
            {
                "chunk": ev.get("chunk_id"),
                "引用原文": short(ev.get("quote"), 200),
                "位置": f"{ev.get('start_offset')}–{ev.get('end_offset')}",
                "已回查": "✅" if ev.get("verified") else "⚠️ 待复核",
                "校验器": ev.get("verifier") or "—",
            }
        )
    return rows


# ---------- 正式报告 ----------
def short_flag(flag: str) -> str:
    """把 `MUST_HAVE_UNKNOWN:req-003` 这类后端标记收成一行可读文本。"""
    text = str(flag)
    for raw, name in (
        ("MUST_HAVE_UNKNOWN:", "缺证据 "),
        ("MUST_HAVE_UNMET:", "不满足 "),
        ("NEEDS_MANUAL_CHECK", "需人工复核"),
    ):
        text = text.replace(raw, name)
    return text


def report_candidate_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for cand in report.get("candidates") or []:
        stats = cand.get("stats") or {}
        rows.append(
            {
                "排名": cand.get("rank"),
                "候选人": cand.get("candidate_id"),
                "总分": fmt_score(cand.get("total_score")),
                "等级": recommendation_label(cand.get("recommendation") or ""),
                "覆盖率": fmt_ratio(stats.get("coverage")),
                "证据": f"{stats.get('verified_evidences', 0)}/{stats.get('evidences', 0)}",
                "需复核": "是" if cand.get("needs_manual_check") else "否",
                "风险标记": "、".join(short_flag(flag) for flag in (cand.get("risk_flags") or [])) or "—",
            }
        )
    return rows


def report_requirement_rows(candidate: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in candidate.get("requirement_scores") or []:
        rows.append(
            {
                "要求": item.get("requirement_id"),
                "类型": "必备" if item.get("type") == "MUST_HAVE" else "加分",
                "权重": item.get("weight"),
                "判定": verdict_label(item.get("verdict")),
                "贡献分": item.get("points"),
                "证据数": len(item.get("evidences") or []),
                "要求原文": short(item.get("requirement_text"), 30),
            }
        )
    return rows


def report_header(report: dict[str, Any]) -> dict[str, Any]:
    summary = report.get("summary") or {}
    return {
        "report_id": report.get("report_id"),
        "job_id": report.get("job_id"),
        "thread_id": report.get("thread_id"),
        "approval_status": report.get("approval_status"),
        "approved_at": report.get("approved_at"),
        "best": summary.get("best_candidate_id"),
        "best_score": fmt_score(summary.get("best_score")),
        "average": fmt_score(summary.get("average_score")),
        "recommendation": recommendation_label(summary.get("recommendation") or ""),
        "candidates": summary.get("candidates"),
    }


# ---------- 评测产物 ----------
def load_eval_artifacts(eval_dir: Path) -> list[dict[str, Any]]:
    """读取 eval/reports/*.json（评测报告 + 指标快照），按修改时间倒序。"""
    if not eval_dir.exists():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(eval_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not (path.name.startswith("eval_") or path.name.startswith("live_metrics_")):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        items.append(
            {
                "name": path.name,
                "path": str(path),
                "kind": "metrics" if path.name.startswith("live_metrics_") else "eval",
                "mtime": path.stat().st_mtime,
                "payload": payload,
            }
        )
    return items


def eval_metric_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    metrics = payload.get("metrics") or {}
    macro = metrics.get("macro") or {}
    micro = metrics.get("micro") or {}
    return [
        {"口径": "macro（按 query 平均）", "Recall": macro.get("recall"), "Precision": macro.get("precision"), "F1": macro.get("f1")},
        {"口径": "micro（按候选累计）", "Recall": micro.get("recall"), "Precision": micro.get("precision"), "F1": micro.get("f1")},
    ]


def eval_per_query_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in (payload.get("metrics") or {}).get("per_query") or []:
        rows.append(
            {
                "query": item.get("query_id"),
                "job": item.get("job_id"),
                "命中": item.get("tp"),
                "误召": item.get("fp"),
                "漏召": item.get("fn"),
                "Recall": item.get("recall"),
                "Precision": item.get("precision"),
                "F1": item.get("f1"),
                "期望": "、".join(item.get("expected") or []),
                "实召": "、".join(item.get("predicted_top_k") or []),
            }
        )
    return rows


def metrics_snapshot_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    score = payload.get("score") or {}
    counts = payload.get("counts") or {}
    return [
        {"指标": "报告数 / 候选数", "值": f"{payload.get('reports')} / {payload.get('candidates')}"},
        {"指标": "分数（avg / min / max）", "值": f"{score.get('avg')} / {score.get('min')} / {score.get('max')}"},
        {"指标": "精判降级率（UNKNOWN 占比）", "值": fmt_ratio(payload.get("unknown_ratio"))},
        {"指标": "缺证据条目占比", "值": fmt_ratio(payload.get("degraded_ratio"))},
        {"指标": "证据命中率", "值": fmt_ratio(payload.get("evidence_hit_rate"))},
        {"指标": "人工复核比例", "值": fmt_ratio(payload.get("needs_manual_check_ratio"))},
        {"指标": "要求条数 / UNKNOWN 条数", "值": f"{counts.get('requirements')} / {counts.get('unknown')}"},
        {"指标": "证据条数 / 已验证", "值": f"{counts.get('evidences')} / {counts.get('verified_evidences')}"},
    ]


# ---------- 候选人卡片（P5 展示重构） ----------
RECOMMENDATION_TONE: dict[str, str] = {
    "STRONG_MATCH": "ok",
    "MATCH": "ok",
    "WEAK_MATCH": "warn",
    "NO_MATCH": "err",
    "INSUFFICIENT_EVIDENCE": "idle",
}

VERDICT_TONE: dict[str, str] = {
    "MET": "ok",
    "PARTIALLY_MET": "warn",
    "UNMET": "err",
    "UNKNOWN": "idle",
}


def _candidate_requirements(candidate: dict[str, Any] | None) -> list[dict[str, Any]]:
    """草稿用 requirement_verdicts，正式报告用 requirement_scores。"""
    candidate = candidate or {}
    return list(candidate.get("requirement_scores") or candidate.get("requirement_verdicts") or [])


def card_badge(
    report_candidate: dict[str, Any] | None,
    draft_candidate: dict[str, Any] | None,
) -> tuple[str, str]:
    """候选卡片的匹配标签与配色：已定稿看 recommendation，未定稿看是否已精判。"""
    if report_candidate and report_candidate.get("recommendation"):
        reco = str(report_candidate["recommendation"])
        meta = RECOMMENDATION_META.get(reco, {})
        return meta.get("label", reco), RECOMMENDATION_TONE.get(reco, "idle")
    if draft_candidate:
        return "待审批", "warn"
    return "待精判", "idle"


def verdict_summary_chips(candidate: dict[str, Any] | None) -> list[tuple[str, str]]:
    """[('满足 3', 'ok'), ('部分 1', 'warn'), ('证据不足 2', 'idle')]；没有精判结果时为空。"""
    counts = (candidate or {}).get("verdict_counts") or {}
    chips: list[tuple[str, str]] = []
    for verdict, label in (("MET", "满足"), ("PARTIALLY_MET", "部分"), ("UNMET", "不满足"), ("UNKNOWN", "证据不足")):
        value = counts.get(verdict)
        if value:
            chips.append((f"{label} {value}", VERDICT_TONE[verdict]))
    return chips


def evidence_highlights(candidate: dict[str, Any] | None, limit: int = 2) -> list[dict[str, Any]]:
    """挑出最有说服力的证据：优先已验证、其次 MET，用于候选卡片直接展示。"""
    highlights: list[dict[str, Any]] = []
    for req in _candidate_requirements(candidate):
        for ev in req.get("evidences") or []:
            quote = ev.get("quote")
            if not quote:
                continue
            highlights.append(
                {
                    "requirement_id": req.get("requirement_id"),
                    "verdict": req.get("verdict"),
                    "quote": short(quote, 180),
                    "verified": bool(ev.get("verified")),
                }
            )
    highlights.sort(key=lambda h: (not h["verified"], h["verdict"] != "MET"))
    return highlights[:limit]


def gap_requirements(candidate: dict[str, Any] | None, limit: int = 4) -> list[dict[str, Any]]:
    """「哪里没覆盖」：UNKNOWN / UNMET / PARTIALLY_MET 逐条列出。"""
    gaps = []
    for req in _candidate_requirements(candidate):
        verdict = req.get("verdict")
        if verdict in {"UNKNOWN", "UNMET", "PARTIALLY_MET"}:
            gaps.append(
                {
                    "requirement_id": req.get("requirement_id"),
                    "verdict": verdict,
                    "label": verdict_label(verdict),
                    "text": short(req.get("requirement_text") or "", 60),
                }
            )
    return gaps[:limit]
