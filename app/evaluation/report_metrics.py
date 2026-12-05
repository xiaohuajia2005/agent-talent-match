"""P4 补充：把正式报告汇总成"验证小结"需要的指标（纯函数，无 IO）。

口径：
- 分数档位：直接用报告里的 recommendation（STRONG/MATCH/WEAK/NO_MATCH/INSUFFICIENT_EVIDENCE）；
- 粗分档（给业务看）：MATCH(≥60) / PARTIAL(40~60) / LOW(<40)；
- 降级率：UNKNOWN 条目数 / 全部要求条目数；同时给"被降级（缺证据）条目数"；
- 证据命中率：verified_evidences / evidences（无证据时记 null，不硬算 0）；
- needs_manual_check 比例：标记候选人 / 全部候选人。
"""

from __future__ import annotations

from typing import Any, Iterable


def _iter_candidates(reports: Iterable[dict[str, Any]]) -> Iterable[tuple[dict[str, Any], dict[str, Any]]]:
    for report in reports:
        for candidate in report.get("candidates") or []:
            if isinstance(candidate, dict):
                yield report, candidate


def coarse_band(score: float) -> str:
    if score >= 60:
        return "MATCH"
    if score >= 40:
        return "PARTIAL"
    return "LOW"


def summarize_reports(reports: Iterable[dict[str, Any]]) -> dict[str, Any]:
    report_list = [r for r in reports if isinstance(r, dict)]

    recommendations: dict[str, int] = {
        "STRONG_MATCH": 0,
        "MATCH": 0,
        "WEAK_MATCH": 0,
        "NO_MATCH": 0,
        "INSUFFICIENT_EVIDENCE": 0,
    }
    bands = {"MATCH": 0, "PARTIAL": 0, "LOW": 0}

    candidates = 0
    manual = 0
    degraded_entries = 0
    requirements = 0
    unknown = 0
    evidences = 0
    verified = 0
    scores: list[float] = []
    details: list[dict[str, Any]] = []

    for report, candidate in _iter_candidates(report_list):
        candidates += 1
        score = float(candidate.get("total_score") or 0.0)
        scores.append(score)
        label = str(candidate.get("recommendation") or "INSUFFICIENT_EVIDENCE")
        recommendations[label] = recommendations.get(label, 0) + 1
        bands[coarse_band(score)] += 1
        if candidate.get("needs_manual_check"):
            manual += 1

        stats = candidate.get("stats") or {}
        requirements += int(stats.get("requirements") or 0)
        unknown += int(stats.get("unknown") or 0)
        degraded_entries += int(stats.get("degraded") or 0)
        evidences += int(stats.get("evidences") or 0)
        verified += int(stats.get("verified_evidences") or 0)

        details.append(
            {
                "report_id": report.get("report_id"),
                "job_id": report.get("job_id"),
                "candidate_id": candidate.get("candidate_id"),
                "total_score": score,
                "recommendation": label,
                "band": coarse_band(score),
                "needs_manual_check": bool(candidate.get("needs_manual_check")),
                "coverage": stats.get("coverage"),
                "requirements": stats.get("requirements"),
                "unknown": stats.get("unknown"),
                "degraded": stats.get("degraded"),
                "evidences": stats.get("evidences"),
                "verified_evidences": stats.get("verified_evidences"),
                "risk_flags": candidate.get("risk_flags") or [],
            }
        )

    def rate(numerator: int, denominator: int) -> float | None:
        return round(numerator / denominator, 4) if denominator else None

    return {
        "reports": len(report_list),
        "candidates": candidates,
        "recommendation_counts": recommendations,
        "band_counts": bands,
        "score": {
            "avg": round(sum(scores) / len(scores), 2) if scores else None,
            "max": round(max(scores), 2) if scores else None,
            "min": round(min(scores), 2) if scores else None,
        },
        "unknown_ratio": rate(unknown, requirements),
        "degraded_ratio": rate(degraded_entries, requirements),
        "evidence_hit_rate": rate(verified, evidences),
        "needs_manual_check_ratio": rate(manual, candidates),
        "counts": {
            "requirements": requirements,
            "unknown": unknown,
            "degraded_entries": degraded_entries,
            "evidences": evidences,
            "verified_evidences": verified,
            "needs_manual_check": manual,
        },
        "candidates_detail": details,
    }
