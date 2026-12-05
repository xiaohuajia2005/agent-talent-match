"""RRF 融合与去重：纯函数单测，不依赖 Qdrant / 网络（ADR-0004 §2.3）。"""

from __future__ import annotations

import pytest

from app.match.recall import merge_rrf
from tests.utils.fake_store import hit


def test_single_vector_score_formula() -> None:
    merged = merge_rrf({"skill_vec": [hit("cand-a", 0.9)]}, k=60)
    assert len(merged) == 1
    assert merged[0].candidate_id == "cand-a"
    assert merged[0].rrf_score == pytest.approx(round(1 / 61, 6))
    assert merged[0].vector_ranks == {"skill_vec": 1}
    assert merged[0].vector_scores == {"skill_vec": 0.9}


def test_scores_accumulate_across_vectors() -> None:
    merged = merge_rrf(
        {
            "skill_vec": [hit("cand-a", 0.9)],
            "summary_vec": [hit("cand-x", 0.95), hit("cand-a", 0.8)],
        },
        k=60,
    )
    by_id = {c.candidate_id: c for c in merged}
    assert by_id["cand-a"].rrf_score == pytest.approx(round(1 / 61 + 1 / 62, 6))
    assert by_id["cand-a"].vector_ranks == {"skill_vec": 1, "summary_vec": 2}
    assert by_id["cand-x"].rrf_score == pytest.approx(round(1 / 61, 6))


def test_duplicate_candidate_in_same_vector_counts_once() -> None:
    """同一候选人的 profile 点与 project 点会同路重复命中，只能按最佳名次计一次。"""
    merged = merge_rrf(
        {"skill_vec": [hit("cand-a", 0.91), hit("cand-a", 0.88, point_id="cand-a-project")]},
        k=60,
    )
    assert len(merged) == 1
    assert merged[0].rrf_score == pytest.approx(round(1 / 61, 6))
    assert merged[0].vector_ranks == {"skill_vec": 1}


def test_multi_channel_beats_single_channel() -> None:
    merged = merge_rrf(
        {
            "skill_vec": [hit("cand-both", 0.6), hit("cand-one", 0.9)],
            "capability_vec": [hit("cand-both", 0.6)],
            "responsibility_vec": [hit("cand-both", 0.6)],
            "summary_vec": [hit("cand-both", 0.6)],
        },
        k=60,
    )
    assert merged[0].candidate_id == "cand-both"
    assert merged[0].vectors_matched == 4
    assert merged[1].candidate_id == "cand-one"


def test_tie_break_is_deterministic_by_candidate_id() -> None:
    merged = merge_rrf(
        {
            "skill_vec": [hit("cand-z", 0.5)],
            "capability_vec": [hit("cand-a", 0.5)],
        },
        k=60,
    )
    # 两路各自第 1 名 -> 同分，按 candidate_id 升序，保证输出可复现
    assert [c.candidate_id for c in merged] == ["cand-a", "cand-z"]
    assert merged[0].rrf_score == merged[1].rrf_score


def test_best_rank_is_exposed() -> None:
    merged = merge_rrf(
        {
            "skill_vec": [hit("cand-z", 0.9), hit("cand-y", 0.8), hit("cand-a", 0.7)],
            "summary_vec": [hit("cand-a", 0.99)],
        },
        k=10,
    )
    assert merged[0].candidate_id == "cand-a"
    assert merged[0].best_rank == 1


def test_k_must_be_positive() -> None:
    with pytest.raises(ValueError):
        merge_rrf({"skill_vec": [hit("cand-a", 0.5)]}, k=0)


def test_empty_input_returns_empty_list() -> None:
    assert merge_rrf({}, k=60) == []
    assert merge_rrf({"skill_vec": []}, k=60) == []


def test_hits_without_doc_id_are_ignored() -> None:
    """payload 缺 doc_id 的脏点不允许进入候选池（否则下游无法回溯）。"""
    bad = hit("cand-a", 0.5, payload={"doc_id": None})
    assert merge_rrf({"skill_vec": [bad]}, k=60) == []
