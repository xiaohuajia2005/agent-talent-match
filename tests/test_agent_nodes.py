"""节点级单测：recall 归一、aggregate 汇总、human_review 路由、finalize 定稿。"""

from __future__ import annotations

import inspect

import pytest

from app.agent import nodes as nodes_module
from app.agent.nodes import (
    aggregate_node,
    finalize_node,
    human_review_node,
    recall_node,
)
from app.config import Settings
from app.errors import AppError, ErrorCode
from tests.utils.agent_fixtures import (
    CAND_ID,
    build_candidate,
    build_job,
    build_recall,
    met_evaluation,
)


def test_recall_node_dedups_and_truncates() -> None:
    candidates = [
        build_candidate(candidate_id=f"cand-{i:04d}") for i in range(3)
    ]
    candidates.append(build_candidate(candidate_id="cand-0000"))  # 重复 id
    recall = build_recall(candidates)

    state = {
        "recall": recall,
        "eval_top_n": 2,
        "thread_id": "thread-abcdefgh",
        "job_id": "job-test0001",
    }
    update = recall_node(state, settings=Settings())

    assert [c["candidate_id"] for c in update["candidates"]] == ["cand-0000", "cand-0001"]
    assert update["recall_summary"]["candidates"] == 2
    assert update["recall_summary"]["jobs_total"] == 3
    assert update["recall_summary"]["chunks"] == 2
    assert update["recall_summary"]["degraded"] is False
    assert update["events"] == ["recall"]


def test_recall_node_default_top_n_comes_from_settings() -> None:
    candidates = [build_candidate(candidate_id=f"cand-{i:04d}") for i in range(5)]
    update = recall_node(
        {"recall": build_recall(candidates)},
        settings=Settings(match_eval_top_n=3),
    )
    assert len(update["candidates"]) == 3


def test_recall_node_flags_degraded_recall() -> None:
    recall = build_recall()
    recall["stats"]["degraded_reason"] = "CHUNKS_UNAVAILABLE"

    update = recall_node({"recall": recall}, settings=Settings())

    assert update["recall_summary"]["degraded"] is True
    assert update["recall_summary"]["note"] == "CHUNKS_UNAVAILABLE"


def test_recall_node_rejects_missing_recall() -> None:
    with pytest.raises(AppError) as exc:
        recall_node({"job": build_job()}, settings=Settings())
    assert exc.value.code == ErrorCode.AGENT_INPUT_INVALID
    assert exc.value.status_code == 422


def test_recall_node_never_touches_qdrant() -> None:
    """架构约束的静态断言：节点的 import 里不允许出现向量库 / 召回服务。"""

    source = inspect.getsource(nodes_module)
    import_lines = [
        line.strip()
        for line in source.splitlines()
        if line.strip().startswith(("import ", "from "))
    ]
    joined = "\n".join(import_lines).lower()
    assert "qdrant" not in joined
    assert "recallservice" not in joined
    assert "vectors" not in joined


def _evaluation(candidate_id: str = CAND_ID, verdict: str = "MET") -> dict:
    payload = met_evaluation(candidate_id)
    payload["requirement_verdicts"][0]["verdict"] = verdict
    payload["requirement_verdicts"][0]["evidences"] = [
        {
            "chunk_id": "cand-test0001-c0",
            "quote": "负责 Python 后端服务开发",
            "start_offset": 17,
            "end_offset": 34,
            "verified": True,
            "verifier": "exact-match-v1",
        }
    ] if verdict in {"MET", "PARTIALLY_MET"} else []
    return {
        "candidate_id": candidate_id,
        "needs_manual_check": False,
        "summary": "ok",
        "degraded_reason": None,
        "attempts": 1,
        "verdict_counts": {
            "MET": 1 if verdict == "MET" else 0,
            "PARTIALLY_MET": 1 if verdict == "PARTIALLY_MET" else 0,
            "UNMET": 1 if verdict == "UNMET" else 0,
            "UNKNOWN": 1,
        },
        "requirement_verdicts": payload["requirement_verdicts"],
    }


def test_aggregate_recomputes_stats() -> None:
    state = {
        "thread_id": "thread-abcdefgh",
        "job_id": "job-test0001",
        "evaluations": [_evaluation(), _evaluation(candidate_id="cand-0002", verdict="UNMET")],
        "recall_summary": {"candidates": 2, "chunks": 2, "degraded": True, "note": "CHUNKS_UNAVAILABLE"},
    }

    update = aggregate_node(state, settings=Settings())
    draft = update["draft"]

    assert draft["status"] == "DRAFT"
    assert draft["stats"]["candidates"] == 2
    assert draft["stats"]["requirements"] == 4
    assert draft["stats"]["MET"] == 1
    assert draft["stats"]["UNMET"] == 1
    assert draft["stats"]["UNKNOWN"] == 2
    assert draft["stats"]["evidences"] == 1
    assert draft["stats"]["verified_evidences"] == 1
    assert any("召回降级" in note for note in draft["notes"])
    assert update["events"] == ["aggregate_draft"]


def test_aggregate_notes_degraded_candidates() -> None:
    degraded = _evaluation()
    degraded["needs_manual_check"] = True
    degraded["degraded_reason"] = "重试耗尽"
    degraded["requirement_verdicts"] = [
        {"requirement_id": "req-001", "verdict": "UNKNOWN", "rationale": "降级", "evidences": []}
    ]

    draft = aggregate_node(
        {"thread_id": "thread-abcdefgh", "job_id": "job-test0001", "evaluations": [degraded]},
        settings=Settings(),
    )["draft"]

    assert draft["candidates"][0]["needs_manual_check"] is True
    assert draft["candidates"][0]["degraded_reason"] == "重试耗尽"
    assert any("需人工复核" in note for note in draft["notes"])


def test_human_review_approve_routes_to_finalize() -> None:
    update = human_review_node({"hr_decision": "approve", "retry_count": 0, "max_retries": 2})
    assert update["route"] == "finalize"
    assert update["hr_decision"] is None
    assert update["events"] == ["human_review:approve"]


def test_human_review_re_evaluate_increments_retry() -> None:
    update = human_review_node({"hr_decision": "re_evaluate", "retry_count": 0, "max_retries": 2})
    assert update["route"] == "evaluate"
    assert update["retry_count"] == 1
    assert update["hr_decision"] is None


def test_human_review_stops_at_max_retries() -> None:
    update = human_review_node({"hr_decision": "re_evaluate", "retry_count": 2, "max_retries": 2})
    assert update["route"] == "finalize"
    assert update["retry_exhausted"] is True
    assert update["events"] == ["human_review:retry_exhausted"]


def test_human_review_without_decision_is_conservative() -> None:
    update = human_review_node({})
    assert update["route"] == "finalize"
    assert update["needs_manual_check"] is True


def test_finalize_marks_status_and_timestamp() -> None:
    draft = aggregate_node(
        {
            "thread_id": "thread-abcdefgh",
            "job_id": "job-test0001",
            "evaluations": [_evaluation()],
        },
        settings=Settings(),
    )["draft"]

    update = finalize_node({"draft": draft, "needs_manual_check": False})
    assert update["draft"]["status"] == "FINALIZED"
    assert update["draft"]["finalized_at"]
    assert update["events"] == ["finalize"]

    manual = finalize_node({"draft": draft, "needs_manual_check": True})
    assert manual["draft"]["status"] == "NEEDS_MANUAL_CHECK"

    exhausted = finalize_node({"draft": draft, "retry_exhausted": True})
    assert exhausted["draft"]["status"] == "NEEDS_MANUAL_CHECK"
    assert any("重评次数已达上限" in note for note in exhausted["draft"]["notes"])
