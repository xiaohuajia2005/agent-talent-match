"""图级单测：中断、审批、重评上限、线程隔离（MemorySaver，零 token）。"""

from __future__ import annotations

import pytest

from app.agent.checkpointer import build_checkpointer
from app.agent.graph import build_match_graph
from app.agent.service import MatchAgentService
from app.clients.llm import MockLLM
from app.config import Settings
from app.errors import AppError, ErrorCode
from tests.utils.agent_fixtures import (
    FakeRecallService,
    build_candidate,
    build_recall,
    met_evaluation,
)


def _service(
    *,
    llm=None,
    settings: Settings | None = None,
    recall: dict | None = None,
    job: dict | None = None,
) -> MatchAgentService:
    settings = settings or Settings(
        langgraph_checkpoint_backend="memory", match_max_retries=2
    )
    graph = build_match_graph(
        checkpointer=build_checkpointer(settings, in_memory=True),
        llm=llm or MockLLM(evaluation_payload=met_evaluation()),
        settings=settings,
    )
    return MatchAgentService(
        graph=graph,
        recall_service=FakeRecallService(job=job, recall=recall),
        settings=settings,
    )


def test_start_pauses_before_human_review() -> None:
    service = _service()
    session = service.start(job_id="job-test0001", job=service.recall_service.job)

    assert session["status"] == "AWAITING_REVIEW"
    assert session["next"] == ["human_review"]
    assert session["retry_count"] == 0
    assert session["max_retries"] == 2
    assert session["draft"]["status"] == "DRAFT"
    assert session["draft"]["stats"]["MET"] == 1
    assert session["draft"]["stats"]["verified_evidences"] == 1
    assert session["recall_summary"]["candidates"] == 1
    assert session["events"] == ["recall", "evaluate", "aggregate_draft"]

    # 只召回一次：图内不再触库
    assert service.recall_service.recall_calls == 1


def test_approve_finalizes_draft() -> None:
    service = _service()
    started = service.start(job_id="job-test0001", job=service.recall_service.job)

    done = service.submit_review(started["thread_id"], decision="approve")

    assert done["status"] == "FINALIZED"
    assert done["next"] == []
    assert done["draft"]["status"] == "FINALIZED"
    assert done["draft"]["finalized_at"]
    assert done["events"][-2:] == ["human_review:approve", "finalize"]


def test_re_evaluate_returns_to_review_and_counts_retry() -> None:
    llm = MockLLM(evaluation_payload=met_evaluation())
    service = _service(llm=llm)
    started = service.start(job_id="job-test0001", job=service.recall_service.job)

    reviewed = service.submit_review(
        started["thread_id"],
        decision="re_evaluate",
        feedback="req-002 的判断太保守，请复核片段里 Qdrant 改造这段。",
    )

    assert reviewed["status"] == "AWAITING_REVIEW"
    assert reviewed["retry_count"] == 1
    assert reviewed["next"] == ["human_review"]
    assert "human_review:re_evaluate" in reviewed["events"]
    assert len(llm.calls) == 2  # 首次精判 + 重评一次
    assert reviewed["draft"]["status"] == "DRAFT"


def test_retry_limit_terminates_without_loop() -> None:
    """max_retries=2：第 3 次 re_evaluate 必须终止在 finalize，且 evaluate 只多跑 2 次。"""

    llm = MockLLM(evaluation_payload=met_evaluation())
    service = _service(
        llm=llm,
        settings=Settings(langgraph_checkpoint_backend="memory", match_max_retries=2),
    )
    session = service.start(job_id="job-test0001", job=service.recall_service.job)
    thread_id = session["thread_id"]

    session = service.submit_review(thread_id, decision="re_evaluate", feedback="第一轮：再看一遍")
    assert session["retry_count"] == 1
    session = service.submit_review(thread_id, decision="re_evaluate", feedback="第二轮：仍不认可")
    assert session["retry_count"] == 2
    assert session["status"] == "AWAITING_REVIEW"

    session = service.submit_review(thread_id, decision="re_evaluate", feedback="第三轮：超限")

    assert session["status"] == "NEEDS_MANUAL_CHECK"
    assert session["retry_exhausted"] is True
    assert session["next"] == []
    assert session["draft"]["status"] == "NEEDS_MANUAL_CHECK"
    assert any("重评次数已达上限" in note for note in session["draft"]["notes"])
    # 1 次首判 + 2 次重评 = 3 次 LLM 精判，之后不再循环
    assert len(llm.calls) == 3
    assert session["events"].count("evaluate") == 3


def test_max_retries_zero_goes_straight_to_finalize() -> None:
    service = _service(
        settings=Settings(langgraph_checkpoint_backend="memory", match_max_retries=0)
    )
    session = service.start(job_id="job-test0001", job=service.recall_service.job)

    done = service.submit_review(session["thread_id"], decision="re_evaluate", feedback="直接重评")

    assert done["status"] == "NEEDS_MANUAL_CHECK"
    assert done["retry_count"] == 0
    assert done["retry_exhausted"] is True


def test_degraded_candidate_surfaces_in_session() -> None:
    bad = met_evaluation()
    bad["requirement_verdicts"][0]["evidences"] = []  # MET 无证据 → 重试耗尽 → 降级
    service = _service(llm=MockLLM(evaluation_payload=bad))

    session = service.start(job_id="job-test0001", job=service.recall_service.job)

    assert session["needs_manual_check"] is True
    candidate = session["draft"]["candidates"][0]
    assert candidate["needs_manual_check"] is True
    assert candidate["attempts"] == 2
    assert all(not v["evidences"] for v in candidate["requirement_verdicts"])
    assert any("需人工复核" in note for note in session["draft"]["notes"])


def test_threads_are_isolated() -> None:
    service = _service()
    first = service.start(job_id="job-test0001", job=service.recall_service.job)
    second = service.start(job_id="job-test0001", job=service.recall_service.job)

    assert first["thread_id"] != second["thread_id"]

    service.submit_review(first["thread_id"], decision="approve")

    assert service.get_session(first["thread_id"])["status"] == "FINALIZED"
    assert service.get_session(second["thread_id"])["status"] == "AWAITING_REVIEW"


def test_unknown_thread_returns_404() -> None:
    service = _service()
    with pytest.raises(AppError) as exc:
        service.get_session("thread-doesnotexist")
    assert exc.value.code == ErrorCode.SESSION_NOT_FOUND
    assert exc.value.status_code == 404


def test_review_on_finalized_session_conflicts() -> None:
    service = _service()
    session = service.start(job_id="job-test0001", job=service.recall_service.job)
    service.submit_review(session["thread_id"], decision="approve")

    with pytest.raises(AppError) as exc:
        service.submit_review(session["thread_id"], decision="approve")
    assert exc.value.code == ErrorCode.SESSION_NOT_PAUSED
    assert exc.value.status_code == 409


def test_review_requires_feedback_for_re_evaluate() -> None:
    service = _service()
    session = service.start(job_id="job-test0001", job=service.recall_service.job)

    with pytest.raises(AppError) as exc:
        service.submit_review(session["thread_id"], decision="re_evaluate", feedback="   ")
    assert exc.value.code == ErrorCode.BAD_REQUEST
    assert exc.value.status_code == 422


def test_start_rejects_missing_job_material() -> None:
    service = _service()
    with pytest.raises(AppError) as exc:
        service.start(job_id="job-test0001")
    assert exc.value.code == ErrorCode.BAD_REQUEST


def test_eval_top_n_limits_candidates() -> None:
    recall = build_recall(
        [build_candidate(candidate_id=f"cand-{i:04d}") for i in range(4)]
    )
    service = _service(recall=recall, settings=Settings(langgraph_checkpoint_backend="memory", match_eval_top_n=2))

    session = service.start(job_id="job-test0001", job=service.recall_service.job)

    assert session["recall_summary"]["jobs_total"] == 4
    assert session["recall_summary"]["candidates"] == 2
    assert len(session["draft"]["candidates"]) == 2


def test_explicit_thread_id_is_respected() -> None:
    service = _service()
    session = service.start(
        job_id="job-test0001",
        job=service.recall_service.job,
        thread_id="thread-fixed0001",
    )
    assert session["thread_id"] == "thread-fixed0001"
    assert service.get_session("thread-fixed0001")["status"] == "AWAITING_REVIEW"
