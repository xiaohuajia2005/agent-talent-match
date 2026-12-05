"""召回服务：多路检索、过滤下推、去重、片段挂载、降级（mock-qdrant，零网络）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from qdrant_client.models import Filter

from app.clients.embedding import MockEmbedding
from app.clients.llm import MockLLM
from app.config import get_settings
from app.contracts import validate_recall_response
from app.errors import AppError, ErrorCode
from app.ingest.qdrant_store import CITY_KEY, YEARS_KEY
from app.match.recall import RecallService
from tests.utils.fake_store import FakeSearcher, chunk, hit

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_JOB: dict[str, Any] = json.loads(
    (ROOT / "examples" / "sample_job.json").read_text(encoding="utf-8")
)


class ExplodingLLM(MockLLM):
    """一旦被调用就炸：用于证明"给了结构化 job 就不会再调 LLM"。"""

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise AssertionError("不应该调用 LLM")


def build_service(searcher: FakeSearcher, *, llm=None) -> RecallService:
    return RecallService(
        store=searcher,
        embedding=MockEmbedding(),
        llm=llm or MockLLM(),
        settings=get_settings(),
    )


def job_body() -> dict[str, Any]:
    return json.loads(json.dumps(SAMPLE_JOB))


def run_recall(searcher: FakeSearcher, **kwargs) -> dict[str, Any]:
    service = build_service(searcher)
    defaults = {"job": job_body(), "job_text": None, "job_id": None}
    defaults.update(kwargs)
    params = service.build_params(**defaults)
    return service.recall(params)


def test_four_vectors_queried_with_cross_side_pairing() -> None:
    searcher = FakeSearcher()
    run_recall(searcher)

    queried = [call["vector"] for call in searcher.calls]
    # 岗位四路 → 候选人四路：职责对经历是唯一跨侧映射
    assert queried == ["skill_vec", "capability_vec", "experience_vec", "summary_vec"]
    assert all(call["limit"] == get_settings().recall_top_k_per_vector for call in searcher.calls)


def test_same_filter_object_passed_to_every_vector_query() -> None:
    """一个 Filter 构造一次、下发四次：这是"只下推、不后筛"的结构性证据。"""
    searcher = FakeSearcher()
    run_recall(searcher)

    filters = [call["filter"] for call in searcher.calls]
    assert all(isinstance(f, Filter) for f in filters)
    assert len({id(f) for f in filters}) == 1

    keys = {
        condition.key
        for condition in filters[0].must
    }
    assert {CITY_KEY, YEARS_KEY} <= keys


def test_no_python_post_filter() -> None:
    """替身故意返回一条不满足 min_years 的命中：服务层不得把它筛掉。

    结合集成测试（真实 Qdrant 筛掉该候选人），两条一起才证明过滤发生在检索层。
    """
    searcher = FakeSearcher(
        hits_by_vector={
            "skill_vec": [
                hit("cand-junior", 0.95, payload={"basic": {"city": "杭州", "years_experience": 0.5}})
            ]
        }
    )
    result = run_recall(searcher)

    ids = [c["candidate_id"] for c in result["candidates"]]
    assert ids == ["cand-junior"], "服务层不得做任何 Python 后过滤"
    assert result["candidates"][0]["payload"]["years_experience"] == 0.5
    assert result["filter"]["pushed_down"] is True
    assert result["filter"]["min_years"] == 3


def test_rrf_ranking_and_raw_scores_preserved() -> None:
    searcher = FakeSearcher(
        hits_by_vector={
            "skill_vec": [hit("cand-a", 0.91), hit("cand-b", 0.88)],
            "capability_vec": [hit("cand-a", 0.81), hit("cand-c", 0.79)],
            "experience_vec": [hit("cand-a", 0.71)],
            "summary_vec": [hit("cand-a", 0.61)],
        }
    )
    result = run_recall(searcher, rrf_k=60)

    first = result["candidates"][0]
    assert first["candidate_id"] == "cand-a"
    assert first["rank"] == 1
    assert first["vectors_matched"] == 4
    assert first["vector_scores"] == {
        "skill_vec": 0.91,
        "capability_vec": 0.81,
        "responsibility_vec": 0.71,  # 岗位侧通道名；实际检索的是候选人 experience_vec
        "summary_vec": 0.61,
    }
    assert first["vector_ranks"] == {
        "skill_vec": 1,
        "capability_vec": 1,
        "responsibility_vec": 1,
        "summary_vec": 1,
    }
    assert first["rrf_score"] == pytest.approx(round(4 / 61, 6))
    assert [c["candidate_id"] for c in result["candidates"]] == ["cand-a", "cand-b", "cand-c"]


def test_chunks_attached_and_capped_per_candidate() -> None:
    searcher = FakeSearcher(
        hits_by_vector={"skill_vec": [hit("cand-a", 0.9)]},
        chunk_hits=[
            chunk("cand-a", 0, 0.5),
            chunk("cand-a", 1, 0.9),
            chunk("cand-a", 2, 0.7),
            chunk("cand-a", 3, 0.1),
            chunk("cand-b", 0, 0.99),
        ],
    )
    result = run_recall(searcher, chunks_per_candidate=2)

    chunks = result["candidates"][0]["chunks"]
    assert len(chunks) == 2
    assert [c["score"] for c in chunks] == [0.9, 0.7]
    assert chunks[0]["chunk_id"] == "cand-a-c1"
    assert result["stats"]["chunks_attached"] == 2
    assert searcher.chunk_calls[0]["doc_ids"] == ["cand-a"]


def test_chunk_search_is_skipped_when_disabled() -> None:
    searcher = FakeSearcher(hits_by_vector={"skill_vec": [hit("cand-a", 0.9)]})
    result = run_recall(searcher, include_chunks=False)

    assert searcher.chunk_calls == []
    assert result["candidates"][0]["chunks"] == []
    assert result["query"]["include_chunks"] is False


def test_empty_chunks_mark_degraded() -> None:
    searcher = FakeSearcher(hits_by_vector={"skill_vec": [hit("cand-a", 0.9)]})
    result = run_recall(searcher)

    assert result["stats"]["chunks_attached"] == 0
    assert result["stats"]["degraded_reason"] == "CHUNKS_UNAVAILABLE"


def test_no_hits_returns_empty_pool_with_reason() -> None:
    result = run_recall(FakeSearcher())

    assert result["candidates"] == []
    assert result["stats"]["candidates_fused"] == 0
    assert result["stats"]["returned"] == 0
    assert result["stats"]["degraded_reason"] == "NO_HITS"
    assert result["stats"]["per_vector_hits"] == {
        "skill_vec": 0,
        "capability_vec": 0,
        "responsibility_vec": 0,
        "summary_vec": 0,
    }


def test_limit_truncates_but_keeps_fused_count() -> None:
    searcher = FakeSearcher(
        hits_by_vector={
            "skill_vec": [hit("cand-a", 0.9), hit("cand-b", 0.8), hit("cand-c", 0.7)]
        }
    )
    result = run_recall(searcher, limit=2)

    assert result["stats"]["candidates_fused"] == 3
    assert result["stats"]["returned"] == 2
    assert [c["rank"] for c in result["candidates"]] == [1, 2]


def test_response_matches_recall_response_contract() -> None:
    searcher = FakeSearcher(
        hits_by_vector={"skill_vec": [hit("cand-a", 0.9)]},
        chunk_hits=[chunk("cand-a", 0, 0.8)],
    )
    validate_recall_response(run_recall(searcher))


def test_job_text_path_parses_with_mock_and_clamps_limit() -> None:
    searcher = FakeSearcher()
    service = build_service(searcher)

    params = service.build_params(
        job=None,
        job_text="示例公司招聘后端工程师，要求 2 年以上 Python 与 Qdrant 经验。",
        job_id=None,
        limit=999,
    )
    assert params.job_id.startswith("job-")
    assert params.limit == get_settings().recall_max_limit
    validate_recall_response(service.recall(params))


def test_structured_job_wins_and_llm_not_called() -> None:
    searcher = FakeSearcher(hits_by_vector={"skill_vec": [hit("cand-a", 0.9)]})
    service = build_service(searcher, llm=ExplodingLLM())

    params = service.build_params(
        job=job_body(), job_text="这段文本不应被解析", job_id=None
    )
    assert params.job_id == SAMPLE_JOB["job_id"]
    service.recall(params)


def test_missing_job_and_text_raises_bad_request() -> None:
    service = build_service(FakeSearcher())
    with pytest.raises(AppError) as exc:
        service.build_params(job=None, job_text="   ", job_id=None)

    assert exc.value.code is ErrorCode.BAD_REQUEST
    assert exc.value.status_code == 422


def test_invalid_job_raises_contract_error() -> None:
    service = build_service(FakeSearcher())
    with pytest.raises(AppError) as exc:
        service.build_params(job={"job_id": "job-x"}, job_text=None, job_id=None)

    assert exc.value.code is ErrorCode.CONTRACT_VALIDATION_FAILED
    assert exc.value.status_code == 422
