"""自由文本 JD 解析：Mock 离线结构化、确定性兜底、契约拦截（ADR-0004 §2.5）。"""

from __future__ import annotations

import pytest

from app.clients.llm import MOCK_JOB_PAYLOAD, MockLLM
from app.contracts import validate_job
from app.errors import AppError, ErrorCode
from app.ingest.jd_parser import (
    SYSTEM_PROMPT,
    normalize_job,
    parse_job,
)
from app.clients.llm import TASK_MARKER_JOB

JD_TEXT = "示例公司招聘后端工程师，要求 2 年以上 Python 经验，熟悉 Qdrant 与 FastAPI。"


def _parse(payload: dict | None = None, *, job_id: str = "job-test0001") -> dict:
    llm = MockLLM(job_payload=payload) if payload is not None else MockLLM()
    return parse_job(JD_TEXT, job_id=job_id, source="jd/test.txt", llm=llm)


def test_system_prompt_carries_job_task_marker() -> None:
    """MockLLM 靠这个标记区分"要简历"还是"要岗位"，标记丢了 mock 就会串味。"""
    assert TASK_MARKER_JOB in SYSTEM_PROMPT


def test_mock_parse_returns_valid_job() -> None:
    job = _parse()

    validate_job(job)  # 不抛即合法
    assert job["schema_version"] == "1.0"
    assert job["job_id"] == "job-test0001"
    assert job["meta"]["source"] == "jd/test.txt"
    assert job["meta"]["parser_version"].startswith("jd-parser")
    assert job["requirements"], "至少要有 1 条要求"


def test_pushdown_targets_are_filled_by_server_not_llm() -> None:
    payload = {
        **MOCK_JOB_PAYLOAD,
        "hard_filters": {
            "cities": ["合肥"],
            "min_years": 2,
            "degrees": ["BACHELOR"],
            "must_have_skills": ["Python"],
            # 故意不给 pushdown_targets，且 LLM 可能给出错误字段名
        },
    }
    job = _parse(payload)

    targets = job["hard_filters"]["pushdown_targets"]
    assert targets == {
        "cities": "payload.basic.city",
        "min_years": "payload.basic.years_experience",
        "degrees": "payload.education_degrees",
        "must_have_skills": "payload.skill_names",
    }


def test_wrong_pushdown_targets_from_llm_are_overwritten() -> None:
    payload = {
        **MOCK_JOB_PAYLOAD,
        "hard_filters": {
            "cities": ["合肥"],
            "min_years": 1,
            "degrees": ["BACHELOR"],
            "pushdown_targets": {"cities": "city"},  # LLM 自作主张
        },
    }
    job = _parse(payload)
    assert job["hard_filters"]["pushdown_targets"]["cities"] == "payload.basic.city"


def test_hard_filters_are_derived_when_missing() -> None:
    payload = {k: v for k, v in MOCK_JOB_PAYLOAD.items() if k != "hard_filters"}
    job = _parse(payload)

    filters = job["hard_filters"]
    assert filters["cities"] == ["合肥"]  # 回落到 basic.city
    assert filters["min_years"] == 2.0  # 取 MUST_HAVE + EXPERIENCE 的最大年限
    assert "BACHELOR" in filters["degrees"]  # 有学历硬要求 -> 放宽到全枚举
    assert {"FastAPI", "Qdrant"} <= set(filters["must_have_skills"])  # 词表回填


def test_negative_years_are_clamped_not_passed_through() -> None:
    payload = {
        **MOCK_JOB_PAYLOAD,
        "hard_filters": {
            "cities": ["合肥"],
            "min_years": -5,
            "degrees": [],
            "must_have_skills": [],
        },
        "requirements": [
            {
                "requirement_id": "req-001",
                "text": "Python 后端开发。",
                "category": "EXPERIENCE",
                "type": "MUST_HAVE",
                "min_years": -3,
                "weight": 0.5,
            }
        ],
    }
    job = _parse(payload)

    assert job["hard_filters"]["min_years"] == 0.0
    assert job["requirements"][0]["min_years"] == 0.0
    validate_job(job)


def test_requirements_ids_are_repaired_and_duplicates_removed() -> None:
    payload = {
        **MOCK_JOB_PAYLOAD,
        "requirements": [
            {"requirement_id": "bad id!", "text": "A", "category": "SKILL", "type": "MUST_HAVE"},
            {"requirement_id": "req-001", "text": "B", "category": "SKILL", "type": "MUST_HAVE"},
            {"requirement_id": "req-001", "text": "C", "category": "SKILL", "type": "MUST_HAVE"},
            {"requirement_id": "req-009", "text": "   ", "category": "SKILL", "type": "MUST_HAVE"},
        ],
    }
    job = _parse(payload)

    ids = [r["requirement_id"] for r in job["requirements"]]
    assert len(ids) == len(set(ids)), "requirement_id 必须唯一"
    assert all(r["text"].strip() for r in job["requirements"]), "空文本要求必须丢弃"


def test_weights_are_normalized_when_over_one() -> None:
    payload = {
        **MOCK_JOB_PAYLOAD,
        "requirements": [
            {"requirement_id": "req-001", "text": "A", "category": "SKILL", "type": "MUST_HAVE", "weight": 0.8},
            {"requirement_id": "req-002", "text": "B", "category": "SKILL", "type": "MUST_HAVE", "weight": 0.8},
        ],
    }
    job = _parse(payload)
    total = sum(r["weight"] for r in job["requirements"])
    assert total <= 1.0 + 1e-6


def test_empty_claims_fall_back_to_unknown_without_evidence() -> None:
    payload = {**MOCK_JOB_PAYLOAD, "claims": []}
    job = _parse(payload)

    claim = job["claims"][0]
    assert claim["status"] == "UNKNOWN"
    assert claim["evidences"] == []


def test_invalid_job_payload_raises_contract_error() -> None:
    payload = {**MOCK_JOB_PAYLOAD, "basic": {"title": "缺字段"}}
    with pytest.raises(AppError) as exc:
        _parse(payload)

    assert exc.value.code is ErrorCode.CONTRACT_VALIDATION_FAILED
    assert exc.value.status_code == 422


def test_normalize_job_drops_unknown_top_level_keys() -> None:
    payload = {**MOCK_JOB_PAYLOAD, "evil_key": "xxx", "eval": "rm -rf /"}
    job = normalize_job(payload, job_id="job-test0002", source="jd/x.txt")

    assert "evil_key" not in job
    assert "eval" not in job
    validate_job(job)
