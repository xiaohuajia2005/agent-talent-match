"""契约样例回归：examples 下 7 份样例必须始终符合 schema；新契约要有反例守护。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.contracts import (
    EVIDENCE,
    MATCH_REPORT_V1,
    RECALL_REQUEST,
    RECALL_RESPONSE,
    REVIEW_REQUEST,
    SESSION,
    validate,
    validate_recall_response,
    validate_report,
    validate_review_request,
    validate_session,
)
from app.errors import AppError, ErrorCode

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def load(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("filename", "schema"),
    [
        ("sample_candidate.json", "candidate.schema.json"),
        ("sample_job.json", "job.schema.json"),
        ("sample_match_report.json", "match_report.schema.json"),
        ("sample_recall_request.json", RECALL_REQUEST),
        ("sample_recall_response.json", RECALL_RESPONSE),
        ("sample_session.json", SESSION),
        ("sample_review_request.json", REVIEW_REQUEST),
        ("sample_report.json", MATCH_REPORT_V1),
    ],
)
def test_examples_match_contracts(filename: str, schema: str) -> None:
    validate(load(filename), schema, label=filename)  # 不抛即通过


def test_evidence_example_shape_is_still_valid() -> None:
    candidate = load("sample_candidate.json")
    evidences = [e for claim in candidate["claims"] for e in claim.get("evidences") or []]
    assert evidences, "样例必须至少带一条证据，否则证据链契约没被覆盖"
    for evidence in evidences:
        validate(evidence, EVIDENCE, label="evidence")


def test_recall_request_requires_job_or_text() -> None:
    with pytest.raises(AppError) as exc:
        validate({"schema_version": "1.0", "limit": 5}, RECALL_REQUEST)
    assert exc.value.code is ErrorCode.CONTRACT_VALIDATION_FAILED


def test_recall_response_requires_pushed_down_true() -> None:
    response = load("sample_recall_response.json")
    response["filter"]["pushed_down"] = False

    with pytest.raises(AppError):
        validate_recall_response(response)


def test_recall_response_rejects_unknown_channel() -> None:
    response = load("sample_recall_response.json")
    response["query"]["vectors"] = ["skill_vec", "vector_that_does_not_exist"]

    with pytest.raises(AppError):
        validate_recall_response(response)


def test_recall_response_chunk_id_must_be_traceable() -> None:
    """chunk_id 必须匹配 (cand|job)-*，否则 P3 无法回查原文。"""
    response = load("sample_recall_response.json")
    response["candidates"][0]["chunks"][0]["chunk_id"] = "chunk-0"

    with pytest.raises(AppError):
        validate_recall_response(response)


# ---------- P3：会话 / 审批契约 ----------
def test_session_draft_requires_verified_evidence_for_met() -> None:
    """草稿里 MET 结论没有 verified=true 证据，必须被契约拦下。"""

    session = load("sample_session.json")
    verdict = session["draft"]["candidates"][0]["requirement_verdicts"][1]  # req-002 MET
    verdict["evidences"][0]["verified"] = False

    with pytest.raises(AppError) as exc:
        validate_session(session)
    assert exc.value.code is ErrorCode.CONTRACT_VALIDATION_FAILED


def test_session_status_enum_is_closed() -> None:
    session = load("sample_session.json")
    session["status"] = "RUNNING"

    with pytest.raises(AppError):
        validate_session(session)


def test_session_retry_count_cannot_exceed_contract_limit() -> None:
    session = load("sample_session.json")
    session["retry_count"] = 9

    with pytest.raises(AppError):
        validate_session(session)


def test_review_request_re_evaluate_requires_feedback() -> None:
    with pytest.raises(AppError) as exc:
        validate_review_request({"schema_version": "1.0", "decision": "re_evaluate"})
    assert exc.value.code is ErrorCode.CONTRACT_VALIDATION_FAILED


def test_review_request_approve_needs_no_feedback() -> None:
    validate_review_request({"schema_version": "1.0", "decision": "approve"})


def test_review_request_rejects_unknown_decision() -> None:
    with pytest.raises(AppError):
        validate_review_request(
            {"schema_version": "1.0", "decision": "reject", "feedback": "x"}
        )


# ---------- P4：正式报告契约 ----------
def test_report_example_is_approved_and_scored() -> None:
    report = load("sample_report.json")

    assert report["approval_status"] == "APPROVED"
    assert report["scoring"]["formula"] == "weighted_average_v1"
    candidate = report["candidates"][0]
    assert abs(sum(row["points"] for row in candidate["requirement_scores"]) - candidate["total_score"]) < 0.02


def test_report_rejects_non_approved_status() -> None:
    report = load("sample_report.json")
    report["approval_status"] = "DRAFT"

    with pytest.raises(AppError):
        validate_report(report)


def test_report_rejects_met_without_verified_evidence() -> None:
    report = load("sample_report.json")
    row = report["candidates"][0]["requirement_scores"][1]  # req-002 MET
    row["evidences"][0]["verified"] = False

    with pytest.raises(AppError):
        validate_report(report)


def test_report_unknown_must_have_null_value() -> None:
    report = load("sample_report.json")
    row = next(
        r for r in report["candidates"][0]["requirement_scores"] if r["verdict"] == "UNKNOWN"
    )
    row["value"] = 0.0

    with pytest.raises(AppError):
        validate_report(report)


def test_report_id_pattern_is_enforced() -> None:
    report = load("sample_report.json")
    report["report_id"] = "report-123"

    with pytest.raises(AppError):
        validate_report(report)
