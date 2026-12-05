"""硬过滤必须生成 Qdrant Filter（ADR-0001 §2.5）—— 这里锁死字段名与结构。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from qdrant_client.models import Filter

from app.ingest.qdrant_store import (
    CITY_KEY,
    DEGREES_KEY,
    PUSHDOWN_CONTRACT,
    SKILLS_KEY,
    YEARS_KEY,
    assert_pushdown_contract,
    build_candidate_filter,
)

ROOT = Path(__file__).resolve().parents[1]
JOB = json.loads((ROOT / "examples" / "sample_job.json").read_text(encoding="utf-8"))
HARD_FILTERS = JOB["hard_filters"]


def test_contract_keys_locked_to_adr() -> None:
    assert PUSHDOWN_CONTRACT == {
        "cities": "basic.city",
        "min_years": "basic.years_experience",
        "degrees": "education_degrees",
        "must_have_skills": "skill_names",
    }


def test_build_filter_returns_qdrant_filter() -> None:
    result = build_candidate_filter(HARD_FILTERS)
    assert isinstance(result, Filter)
    assert result.must is not None
    assert len(result.must) == 4


def test_city_condition_uses_match_any() -> None:
    result = build_candidate_filter(HARD_FILTERS)
    city = next(c for c in result.must if c.key == CITY_KEY)
    assert city.match.any == HARD_FILTERS["cities"]


def test_years_condition_uses_range_gte() -> None:
    result = build_candidate_filter(HARD_FILTERS)
    years = next(c for c in result.must if c.key == YEARS_KEY)
    assert years.range.gte == float(HARD_FILTERS["min_years"])


def test_degrees_and_skills_conditions() -> None:
    result = build_candidate_filter(HARD_FILTERS)
    degrees = next(c for c in result.must if c.key == DEGREES_KEY)
    skills = next(c for c in result.must if c.key == SKILLS_KEY)
    assert degrees.match.any == HARD_FILTERS["degrees"]
    assert skills.match.any == HARD_FILTERS["must_have_skills"]


def test_missing_min_years_skips_range() -> None:
    filters = {k: v for k, v in HARD_FILTERS.items() if k != "min_years"}
    result = build_candidate_filter(filters)
    assert all(c.key != YEARS_KEY for c in result.must)


def test_pushdown_drift_is_rejected() -> None:
    broken = dict(HARD_FILTERS)
    broken["pushdown_targets"] = dict(HARD_FILTERS["pushdown_targets"])
    broken["pushdown_targets"]["cities"] = "payload.city"  # 私自改字段名
    with pytest.raises(ValueError) as exc:
        assert_pushdown_contract(broken)
    assert "不一致" in str(exc.value)


def test_empty_hard_filters_yield_empty_must() -> None:
    result = build_candidate_filter({})
    assert result.must == []
