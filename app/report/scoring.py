"""MatchReport 纯函数打分（P4，ADR-0006 §2）。

输入只有 P3 已产出的草稿与岗位权重，**不调用 LLM、不召回、不读 Qdrant**。
分项 points 先算、总分再逐项加总，保证"分项和 == 总分"可被人逐条复核。
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any

REPORT_SCHEMA_VERSION = "1.0"
FORMULA = "weighted_average_v1"
VERDICT_VALUES: dict[str, float | None] = {
    "MET": 1.0,
    "PARTIALLY_MET": 0.5,
    "UNMET": 0.0,
    "UNKNOWN": None,
}
EVIDENCE_REQUIRED_VERDICTS = ("MET", "PARTIALLY_MET")
REPORT_TYPES = ("MUST_HAVE", "NICE_TO_HAVE")
THRESHOLDS: tuple[tuple[float, str], ...] = (
    (80.0, "STRONG_MATCH"),
    (60.0, "MATCH"),
    (40.0, "WEAK_MATCH"),
)
FALLBACK_RECOMMENDATION = "NO_MATCH"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"


def new_report_id(thread_id: str, job_id: str) -> str:
    """同一会话 + 同一岗位派生稳定 ID，approve 幂等。"""

    digest = sha256(f"{thread_id}:{job_id}".encode("utf-8")).hexdigest()[:12]
    return f"rep-{digest}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def recommendation_for(total_score: float, *, scored: int) -> str:
    if scored <= 0:
        return INSUFFICIENT
    for floor, label in THRESHOLDS:
        if total_score >= floor:
            return label
    return FALLBACK_RECOMMENDATION


def clamp_weight(value: Any) -> float:
    """权重清洗：非数字→0，负数→0，超过 1→1（契约上限）。"""

    try:
        weight = float(value)
    except (TypeError, ValueError):
        return 0.0
    if weight != weight:  # NaN
        return 0.0
    return max(0.0, min(1.0, weight))


def _requirement_index(job: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for req in job.get("requirements") or []:
        if not isinstance(req, dict):
            continue
        rid = req.get("requirement_id")
        if isinstance(rid, str) and rid:
            items.append(req)
    return items


def _verdict_index(candidate: dict[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for verdict in candidate.get("requirement_verdicts") or []:
        if not isinstance(verdict, dict):
            continue
        rid = verdict.get("requirement_id")
        if isinstance(rid, str) and rid:
            index[rid] = verdict
    return index


def score_candidate(
    *,
    candidate: dict[str, Any],
    job: dict[str, Any],
    rank: int,
) -> dict[str, Any]:
    """单个候选人的分项得分 + 总分（ADR-0006 §2.2 的 8 步）。"""

    requirements = _requirement_index(job)
    verdicts = _verdict_index(candidate)

    rows: list[dict[str, Any]] = []
    degraded_ids: list[str] = []
    evidence_missing_ids: list[str] = []
    evidence_total = 0
    verified_total = 0

    for req in requirements:
        rid = str(req["requirement_id"])
        verdict_node = verdicts.get(rid) or {}
        verdict = verdict_node.get("verdict")
        if verdict not in VERDICT_VALUES:
            verdict = "UNKNOWN"
        evidences = [e for e in (verdict_node.get("evidences") or []) if isinstance(e, dict)]
        evidence_total += len(evidences)
        verified_total += sum(1 for e in evidences if e.get("verified") is True)

        if verdict in EVIDENCE_REQUIRED_VERDICTS and not any(
            e.get("verified") is True for e in evidences
        ):
            # 兜底闸门：P3 已保证不会出现；草稿被外部改写时在这里降级，而不是给分
            degraded_ids.append(rid)
            evidence_missing_ids.append(rid)
            verdict = "UNKNOWN"

        req_type = req.get("type")
        if req_type not in REPORT_TYPES:
            req_type = "MUST_HAVE"

        rows.append(
            {
                "requirement_id": rid,
                "requirement_text": str(req.get("text") or "")[:500],
                "type": req_type,
                "weight": clamp_weight(req.get("weight")),
                "verdict": verdict,
                "value": VERDICT_VALUES[verdict],
                "weighted_score": 0.0,
                "points": 0.0,
                "evidences": evidences,
            }
        )

    scored_rows = [row for row in rows if row["value"] is not None]
    total_weight = sum(row["weight"] for row in scored_rows)
    normalization = "raw"
    if scored_rows and total_weight <= 0:
        for row in scored_rows:
            row["weight"] = 1.0
        total_weight = float(len(scored_rows))
        normalization = "uniform_fallback"

    for row in rows:
        value = row["value"]
        if value is None or total_weight <= 0:
            row["weighted_score"] = 0.0
            row["points"] = 0.0
            continue
        row["weighted_score"] = round(row["weight"] * value, 4)
        row["points"] = round(100.0 * row["weight"] * value / total_weight, 2)

    total_score = round(sum(row["points"] for row in rows), 2)
    all_weight = sum(row["weight"] for row in rows)
    coverage = 1.0 if all_weight <= 0 else round(total_weight / all_weight, 4)

    flags: list[str] = []
    flags += [f"MUST_HAVE_UNMET:{rid}" for rid in _must_ids(rows, "UNMET")]
    flags += [f"MUST_HAVE_UNKNOWN:{rid}" for rid in _must_ids(rows, "UNKNOWN")]
    flags += [f"EVIDENCE_MISSING:{rid}" for rid in evidence_missing_ids]

    return {
        "candidate_id": str(candidate.get("candidate_id") or ""),
        "rank": int(rank),
        "total_score": total_score,
        "recommendation": recommendation_for(total_score, scored=len(scored_rows)),
        "weight_normalization": normalization,
        "requirement_scores": rows,
        "stats": {
            "requirements": len(rows),
            "scored": len(scored_rows),
            "unknown": len(rows) - len(scored_rows),
            "degraded": len(degraded_ids),
            "coverage": coverage,
            "evidences": evidence_total,
            "verified_evidences": verified_total,
        },
        "risk_flags": flags,
        "needs_manual_check": bool(candidate.get("needs_manual_check")) or bool(degraded_ids),
        "degraded": bool(degraded_ids),
    }


def _must_ids(rows: list[dict[str, Any]], verdict: str) -> list[str]:
    return [
        row["requirement_id"]
        for row in rows
        if row["type"] == "MUST_HAVE" and row["verdict"] == verdict
    ]


def build_report(
    *,
    thread_id: str,
    job_id: str,
    job: dict[str, Any],
    draft: dict[str, Any],
    approved_at: str | None = None,
) -> dict[str, Any]:
    """把已批准草稿转成正式报告（纯计算，可在测试里直接调用）。"""

    approved = approved_at or now_iso()
    basic = job.get("basic") or {}
    candidates: list[dict[str, Any]] = []
    for index, item in enumerate(draft.get("candidates") or [], start=1):
        if not isinstance(item, dict) or not item.get("candidate_id"):
            continue
        candidates.append(
            score_candidate(candidate=item, job=job, rank=int(item.get("rank") or index))
        )

    best = None
    for item in candidates:
        if best is None or (item["total_score"], -item["rank"]) > (
            best["total_score"],
            -best["rank"],
        ):
            best = item

    average = (
        round(sum(item["total_score"] for item in candidates) / len(candidates), 2)
        if candidates
        else 0.0
    )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_id": new_report_id(thread_id, job_id),
        "job_id": job_id,
        "thread_id": thread_id,
        "approval_status": "APPROVED",
        "created_at": approved,
        "approved_at": approved,
        "scoring": {
            "formula": FORMULA,
            "values": {"MET": 1.0, "PARTIALLY_MET": 0.5, "UNMET": 0.0},
            "denominator": "scored_requirements",
        },
        "job_snapshot": {
            "title": basic.get("title"),
            "company": basic.get("company"),
            "city": basic.get("city"),
        },
        "candidates": candidates,
        "summary": {
            "candidates": len(candidates),
            "best_candidate_id": best["candidate_id"] if best else None,
            "best_score": best["total_score"] if best else None,
            "average_score": average,
            "recommendation": best["recommendation"] if best else INSUFFICIENT,
        },
    }
