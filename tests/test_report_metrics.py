"""P4 补充：报告指标汇总口径（纯函数）。"""

from __future__ import annotations

from app.evaluation.report_metrics import coarse_band, summarize_reports


def _candidate(score: float, *, recommendation: str | None = None, manual: bool = False,
               unknown: int = 0, requirements: int = 5, degraded: int = 0,
               evidences: int = 4, verified: int = 4) -> dict:
    label = recommendation or ("INSUFFICIENT_EVIDENCE" if unknown == requirements else coarse_band(score))
    return {
        "candidate_id": f"cand-{int(score)}",
        "total_score": score,
        "recommendation": label,
        "needs_manual_check": manual,
        "risk_flags": [],
        "stats": {
            "requirements": requirements,
            "scored": requirements - unknown,
            "unknown": unknown,
            "degraded": degraded,
            "coverage": round((requirements - unknown) / requirements, 4) if requirements else 0.0,
            "evidences": evidences,
            "verified_evidences": verified,
        },
    }


def test_coarse_band_boundaries() -> None:
    assert coarse_band(60.0) == "MATCH"
    assert coarse_band(59.99) == "PARTIAL"
    assert coarse_band(40.0) == "PARTIAL"
    assert coarse_band(39.9) == "LOW"


def test_summarize_reports_aggregates_distributions_and_rates() -> None:
    reports = [
        {
            "report_id": "rep-aaaaaaaaaaaa",
            "job_id": "job-live-0001",
            "candidates": [
                _candidate(70.84, recommendation="MATCH"),
                _candidate(45.0, recommendation="WEAK_MATCH", unknown=2, degraded=2, manual=True),
            ],
        },
        {
            "report_id": "rep-bbbbbbbbbbbb",
            "job_id": "job-live-0002",
            "candidates": [
                _candidate(0.0, recommendation="INSUFFICIENT_EVIDENCE", unknown=5, requirements=5,
                           evidences=0, verified=0),
            ],
        },
    ]

    summary = summarize_reports(reports)

    assert summary["reports"] == 2
    assert summary["candidates"] == 3
    assert summary["recommendation_counts"]["MATCH"] == 1
    assert summary["recommendation_counts"]["INSUFFICIENT_EVIDENCE"] == 1
    assert summary["band_counts"] == {"MATCH": 1, "PARTIAL": 1, "LOW": 1}
    assert summary["counts"]["requirements"] == 15
    assert summary["counts"]["unknown"] == 7
    assert summary["unknown_ratio"] == round(7 / 15, 4)
    assert summary["degraded_ratio"] == round(2 / 15, 4)
    assert summary["counts"]["evidences"] == 8
    assert summary["counts"]["verified_evidences"] == 8
    assert summary["evidence_hit_rate"] == 1.0
    assert summary["needs_manual_check_ratio"] == round(1 / 3, 4)
    assert summary["score"]["max"] == 70.84
    assert summary["score"]["min"] == 0.0


def test_summarize_reports_returns_null_when_no_evidence_or_requirements() -> None:
    reports = [
        {
            "report_id": "rep-cccccccccccc",
            "job_id": "job-empty",
            "candidates": [_candidate(0.0, requirements=0, evidences=0, verified=0,
                                      recommendation="INSUFFICIENT_EVIDENCE")],
        }
    ]

    summary = summarize_reports(reports)

    assert summary["unknown_ratio"] is None
    assert summary["evidence_hit_rate"] is None
    assert summary["counts"]["requirements"] == 0


def test_summarize_reports_ignores_malformed_candidates() -> None:
    summary = summarize_reports(
        [{"report_id": "rep-dddddddddddd", "job_id": "job-x", "candidates": ["oops", None]}]
    )

    assert summary["candidates"] == 0
    assert summary["band_counts"] == {"MATCH": 0, "PARTIAL": 0, "LOW": 0}
