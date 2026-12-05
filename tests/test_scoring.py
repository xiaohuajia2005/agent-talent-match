"""P4 打分纯函数单测：公式可复算、权重边界、证据缺失降级（ADR-0006 §2）。"""

from __future__ import annotations

import inspect

import pytest

from app.contracts import validate_report
from app.evaluation import metrics as evaluation_metrics
from app.report import scoring as report_scoring
from app.report.scoring import (
    INSUFFICIENT,
    build_report,
    new_report_id,
    recommendation_for,
    score_candidate,
)
from tests.utils.agent_fixtures import CAND_ID, build_job, evidence


def test_report_and_evaluation_modules_have_no_agent_dependencies() -> None:
    """P4 边界：打分与评测不得 import LangGraph / LangChain / Qdrant / LLM。"""

    forbidden = ("langgraph", "langchain", "qdrant", "app.agent", "app.clients")
    for module in (report_scoring, evaluation_metrics):
        source = inspect.getsource(module)
        for token in forbidden:
            assert token not in source, f"{module.__name__} 不应出现 {token}"


def _verified(**kwargs) -> dict:
    item = evidence(**kwargs)
    item.update({"verified": True, "verifier": "exact-match-v1", "verified_at": "2026-12-05T00:00:00+00:00"})
    return item


def _job(*specs: tuple[str, float, str]) -> dict:
    return {
        "schema_version": "1.0",
        "job_id": "job-test0001",
        "basic": {"title": "后端工程师", "company": "示例科技", "city": "合肥"},
        "requirements": [
            {
                "requirement_id": rid,
                "text": f"{rid} 要求",
                "category": "SKILL",
                "type": rtype,
                "weight": weight,
            }
            for rid, weight, rtype in specs
        ],
    }


def _candidate(*verdicts: tuple[str, str, list[dict]]) -> dict:
    return {
        "candidate_id": CAND_ID,
        "needs_manual_check": False,
        "requirement_verdicts": [
            {
                "requirement_id": rid,
                "verdict": verdict,
                "rationale": "测试",
                "evidences": evidences,
            }
            for rid, verdict, evidences in verdicts
        ],
    }


def test_weighted_formula_is_recomputable() -> None:
    job = _job(("req-001", 0.5, "MUST_HAVE"), ("req-002", 0.3, "NICE_TO_HAVE"), ("req-003", 0.2, "NICE_TO_HAVE"))
    cand = _candidate(
        ("req-001", "MET", [_verified()]),
        ("req-002", "PARTIALLY_MET", [_verified()]),
        ("req-003", "UNKNOWN", []),
    )

    result = score_candidate(candidate=cand, job=job, rank=1)

    points = {row["requirement_id"]: row["points"] for row in result["requirement_scores"]}
    assert points == {"req-001": 62.5, "req-002": 18.75, "req-003": 0.0}
    assert result["total_score"] == 81.25
    assert round(sum(points.values()), 2) == result["total_score"]
    assert result["recommendation"] == "STRONG_MATCH"
    assert result["stats"]["scored"] == 2
    assert result["stats"]["unknown"] == 1
    assert result["stats"]["coverage"] == 0.8  # 已判权重 0.8 / 全部权重 1.0
    assert result["weight_normalization"] == "raw"
    assert result["degraded"] is False


def test_unknown_leaves_denominator_and_lowers_coverage() -> None:
    job = _job(("req-001", 0.2, "MUST_HAVE"), ("req-002", 0.8, "MUST_HAVE"))
    cand = _candidate(("req-001", "MET", [_verified()]), ("req-002", "UNKNOWN", []))

    result = score_candidate(candidate=cand, job=job, rank=1)

    assert result["requirement_scores"][0]["points"] == 100.0
    assert result["stats"]["coverage"] == 0.2
    assert "MUST_HAVE_UNKNOWN:req-002" in result["risk_flags"]
    assert result["recommendation"] == "STRONG_MATCH"


def test_all_unknown_is_insufficient_evidence() -> None:
    job = _job(("req-001", 0.6, "MUST_HAVE"))
    cand = _candidate(("req-001", "UNKNOWN", []))

    result = score_candidate(candidate=cand, job=job, rank=1)

    assert result["total_score"] == 0.0
    assert result["recommendation"] == INSUFFICIENT
    assert result["stats"]["scored"] == 0


def test_zero_weights_trigger_uniform_fallback() -> None:
    job = _job(("req-001", 0.0, "MUST_HAVE"), ("req-002", 0.0, "NICE_TO_HAVE"))
    cand = _candidate(("req-001", "MET", [_verified()]), ("req-002", "UNMET", []))

    result = score_candidate(candidate=cand, job=job, rank=1)

    assert result["weight_normalization"] == "uniform_fallback"
    assert [row["weight"] for row in result["requirement_scores"]] == [1.0, 1.0]
    assert result["total_score"] == 50.0
    assert result["stats"]["coverage"] == 1.0
    assert "MUST_HAVE_UNMET:req-001" not in result["risk_flags"]


def test_weights_are_clamped_to_contract_range() -> None:
    job = _job(("req-001", 2.0, "MUST_HAVE"), ("req-002", -0.5, "NICE_TO_HAVE"))
    cand = _candidate(("req-001", "MET", [_verified()]), ("req-002", "MET", [_verified()]))

    result = score_candidate(candidate=cand, job=job, rank=1)

    assert [row["weight"] for row in result["requirement_scores"]] == [1.0, 0.0]
    assert result["total_score"] == 100.0


def test_met_without_verified_evidence_degrades_instead_of_scoring() -> None:
    job = _job(("req-001", 1.0, "MUST_HAVE"))
    unverified = evidence()
    unverified["verified"] = False
    cand = _candidate(("req-001", "MET", [unverified]))

    result = score_candidate(candidate=cand, job=job, rank=1)

    row = result["requirement_scores"][0]
    assert row["verdict"] == "UNKNOWN"
    assert row["value"] is None
    assert row["points"] == 0.0
    assert result["degraded"] is True
    assert result["needs_manual_check"] is True
    assert result["stats"]["degraded"] == 1
    assert result["risk_flags"] == ["MUST_HAVE_UNKNOWN:req-001", "EVIDENCE_MISSING:req-001"]
    assert result["recommendation"] == INSUFFICIENT


def test_met_without_any_evidence_degrades() -> None:
    job = _job(("req-001", 1.0, "MUST_HAVE"))
    cand = _candidate(("req-001", "MET", []))

    result = score_candidate(candidate=cand, job=job, rank=1)

    assert result["requirement_scores"][0]["verdict"] == "UNKNOWN"
    assert result["degraded"] is True


def test_missing_verdict_is_treated_as_unknown() -> None:
    job = _job(("req-001", 0.5, "MUST_HAVE"), ("req-002", 0.5, "NICE_TO_HAVE"))
    cand = _candidate(("req-001", "MET", [_verified()]))

    result = score_candidate(candidate=cand, job=job, rank=1)

    assert [row["verdict"] for row in result["requirement_scores"]] == ["MET", "UNKNOWN"]
    assert result["total_score"] == 100.0


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (100.0, "STRONG_MATCH"),
        (80.0, "STRONG_MATCH"),
        (79.99, "MATCH"),
        (60.0, "MATCH"),
        (59.99, "WEAK_MATCH"),
        (40.0, "WEAK_MATCH"),
        (0.0, "NO_MATCH"),
    ],
)
def test_recommendation_thresholds(score: float, expected: str) -> None:
    assert recommendation_for(score, scored=1) == expected


def test_report_id_is_stable_and_prefixed() -> None:
    first = new_report_id("thread-0001abcdef", "job-0001")
    second = new_report_id("thread-0001abcdef", "job-0001")

    assert first == second
    assert first.startswith("rep-")
    assert 8 <= len(first) - 4 <= 24


def test_build_report_ranks_and_summary() -> None:
    job = build_job()
    strong = {
        "candidate_id": "cand-0001",
        "requirement_verdicts": [
            {"requirement_id": "req-001", "verdict": "MET", "rationale": "", "evidences": [_verified()]},
            {"requirement_id": "req-002", "verdict": "MET", "rationale": "", "evidences": [_verified()]},
        ],
    }
    weak = {
        "candidate_id": "cand-0002",
        "needs_manual_check": True,
        "requirement_verdicts": [
            {"requirement_id": "req-001", "verdict": "PARTIALLY_MET", "rationale": "", "evidences": [_verified()]},
            {"requirement_id": "req-002", "verdict": "UNMET", "rationale": "", "evidences": []},
        ],
    }

    report = build_report(
        thread_id="thread-0001abcdef",
        job_id=job["job_id"],
        job=job,
        draft={"candidates": [strong, weak]},
        approved_at="2026-12-05T00:00:00+00:00",
    )

    assert report["report_id"] == new_report_id("thread-0001abcdef", job["job_id"])
    assert [c["rank"] for c in report["candidates"]] == [1, 2]
    assert report["summary"]["best_candidate_id"] == "cand-0001"
    assert report["summary"]["best_score"] == 100.0
    assert report["summary"]["candidates"] == 2
    assert report["summary"]["average_score"] == round((100.0 + 30.0) / 2, 2)
    assert report["summary"]["recommendation"] == "STRONG_MATCH"
    assert report["approval_status"] == "APPROVED"
    assert report["created_at"] == report["approved_at"] == "2026-12-05T00:00:00+00:00"
    assert report["job_snapshot"]["title"] == "后端工程师"


def test_built_report_passes_contract() -> None:
    job = build_job()
    cand = {
        "candidate_id": CAND_ID,
        "requirement_verdicts": [
            {"requirement_id": "req-001", "verdict": "MET", "rationale": "", "evidences": [_verified()]},
            {"requirement_id": "req-002", "verdict": "UNKNOWN", "rationale": "", "evidences": []},
        ],
    }

    report = build_report(
        thread_id="thread-0001abcdef", job_id=job["job_id"], job=job, draft={"candidates": [cand]}
    )

    validate_report(report)  # 不抛即通过
    assert report["candidates"][0]["total_score"] == 100.0
