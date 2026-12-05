"""简历解析规范化：真实 LLM 输出与契约之间的兜底（P1 硬化）。"""

from __future__ import annotations

from app.ingest.parser import normalize_candidate


def _payload(**claim: object) -> dict:
    base = {
        "basic": {
            "name": "张伟",
            "target_title": "后端工程师",
            "city": "杭州",
            "years_experience": 6,
            "education": [
                {
                    "degree": "BACHELOR",
                    "school": "浙江工业大学",
                    "major": "计算机科学与技术",
                    "start_year": 2015,
                    "end_year": 2019,
                }
            ],
        },
        "skills": [{"name": "Python", "level": "ADVANCED"}],
        "experiences": [],
        "projects": [],
        "claims": [claim],
        "meta": {"language": "zh"},
    }
    return base


def _normalize(payload: dict) -> dict:
    return normalize_candidate(payload, doc_id="cand-abc1234567", source_file="resume.pdf")


def test_string_evidences_are_dropped_and_status_downgraded() -> None:
    payload = _payload(
        claim_id="claim-001",
        field="experience",
        statement="6 年后端开发经验",
        status="MET",
        evidences=["个人简介：6 年后端开发经验"],
    )

    claim = _normalize(payload)["claims"][0]

    assert claim["evidences"] == []
    assert claim["status"] == "UNKNOWN"
    assert "ADR-0002" in claim["note"]


def test_object_evidences_are_kept() -> None:
    evidence = {
        "chunk_id": "cand-abc1234567-c0",
        "doc_id": "cand-abc1234567",
        "source_type": "resume",
        "quote": "6 年后端开发经验",
        "start_offset": 0,
        "end_offset": 10,
        "verified": False,
    }
    payload = _payload(
        claim_id="claim-001",
        field="experience",
        statement="6 年后端开发经验",
        status="MET",
        evidences=[evidence],
    )

    claim = _normalize(payload)["claims"][0]

    assert claim["evidences"] == [evidence]
    assert claim["status"] == "MET"


def test_unmet_claim_keeps_status_when_evidences_are_strings() -> None:
    payload = _payload(
        claim_id="claim-002",
        field="skill",
        statement="没有 Rust 经验",
        status="UNMET",
        evidences=["未提及 Rust"],
    )

    claim = _normalize(payload)["claims"][0]

    assert claim["evidences"] == []
    assert claim["status"] == "UNMET"


def test_all_claims_invalid_falls_back_to_default_claim() -> None:
    payload = _payload()
    payload["claims"] = ["oops"]

    claims = _normalize(payload)["claims"]

    assert len(claims) == 1
    assert claims[0]["claim_id"] == "claim-none"
    assert claims[0]["status"] == "UNKNOWN"
