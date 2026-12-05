"""P4 服务层联调：approve 落库、re_evaluate 不落库、重评上限终止不落库（零 token）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent.checkpointer import build_checkpointer
from app.agent.graph import build_match_graph
from app.agent.service import MatchAgentService
from app.clients.llm import MockLLM
from app.config import Settings
from app.contracts import validate_report
from app.errors import AppError, ErrorCode
from app.report.service import ReportService
from app.report.store import ReportStore
from tests.utils.agent_fixtures import FakeRecallService, build_job, met_evaluation


def _settings() -> Settings:
    return Settings(langgraph_checkpoint_backend="memory", match_max_retries=2)


def _service(tmp_path: Path, *, job: dict | None = None) -> MatchAgentService:
    settings = _settings()
    graph = build_match_graph(
        checkpointer=build_checkpointer(settings, in_memory=True),
        llm=MockLLM(evaluation_payload=met_evaluation()),
        settings=settings,
    )
    report_service = ReportService(store=ReportStore(tmp_path / "app.sqlite"), settings=settings)
    return MatchAgentService(
        graph=graph,
        recall_service=FakeRecallService(job=job),
        settings=settings,
        report_service=report_service,
    )


def test_start_does_not_create_report(tmp_path: Path) -> None:
    service = _service(tmp_path)
    session = service.start(job_id="job-test0001", job=service.recall_service.job)

    assert "report_id" not in session
    assert service.report_service.list_by_job("job-test0001")["count"] == 0


def test_approve_publishes_single_report(tmp_path: Path) -> None:
    service = _service(tmp_path)
    started = service.start(job_id="job-test0001", job=service.recall_service.job)

    done = service.submit_review(started["thread_id"], decision="approve")

    assert done["status"] == "FINALIZED"
    report_id = done["report_id"]
    assert report_id.startswith("rep-")

    listing = service.report_service.list_by_job("job-test0001")
    assert listing["count"] == 1
    report = listing["reports"][0]
    validate_report(report)
    assert report["report_id"] == report_id
    assert report["thread_id"] == started["thread_id"]
    assert report["approval_status"] == "APPROVED"
    assert report["candidates"][0]["candidate_id"] == "cand-test0001"
    # req-001 MET(0.6) + req-002 UNKNOWN(0.4) → 分母 0.6，得分 100
    assert report["candidates"][0]["total_score"] == 100.0
    assert report["summary"]["recommendation"] == "STRONG_MATCH"

    # 再查会话仍然带同一个 report_id（跨请求稳定）
    again = service.get_session(started["thread_id"])
    assert again["report_id"] == report_id
    assert service.report_service.get(report_id)["report_id"] == report_id


def test_re_evaluate_does_not_publish(tmp_path: Path) -> None:
    service = _service(tmp_path)
    started = service.start(job_id="job-test0001", job=service.recall_service.job)

    reviewed = service.submit_review(
        started["thread_id"], decision="re_evaluate", feedback="请复核向量检索那段原文"
    )

    assert reviewed["status"] == "AWAITING_REVIEW"
    assert reviewed["retry_count"] == 1
    assert "report_id" not in reviewed
    assert service.report_service.list_by_job("job-test0001")["count"] == 0

    done = service.submit_review(started["thread_id"], decision="approve")
    assert done["report_id"]
    assert service.report_service.list_by_job("job-test0001")["count"] == 1


def test_retry_exhausted_ends_without_report(tmp_path: Path) -> None:
    service = _service(tmp_path)
    started = service.start(job_id="job-test0001", job=service.recall_service.job)

    service.submit_review(started["thread_id"], decision="re_evaluate", feedback="第一轮")
    service.submit_review(started["thread_id"], decision="re_evaluate", feedback="第二轮")
    exhausted = service.submit_review(started["thread_id"], decision="re_evaluate", feedback="第三轮超限")

    assert exhausted["status"] == "NEEDS_MANUAL_CHECK"
    assert exhausted["retry_exhausted"] is True
    assert exhausted["next"] == []
    assert "report_id" not in exhausted
    assert service.report_service.list_by_job("job-test0001")["count"] == 0

    with pytest.raises(AppError) as exc:
        service.submit_review(started["thread_id"], decision="approve")
    assert exc.value.code is ErrorCode.SESSION_NOT_PAUSED


def test_publish_failure_is_loud(tmp_path: Path) -> None:
    service = _service(tmp_path)

    with pytest.raises(AppError) as exc:
        service.report_service.publish(
            thread_id="thread-0001abcdef",
            job_id="job-test0001",
            job=build_job(requirements=[]),
            draft={"candidates": []},
        )

    assert exc.value.code is ErrorCode.REPORT_BUILD_FAILED
    assert exc.value.status_code == 500
    assert service.report_service.list_by_job("job-test0001")["count"] == 0


def test_report_db_is_separate_from_checkpoint(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.start(job_id="job-test0001", job=service.recall_service.job)

    assert Path(service.report_service.store.path) == tmp_path / "app.sqlite"
    assert service.settings.langgraph_checkpoint_backend == "memory"


def test_session_exposes_report_id_even_when_not_finalized(tmp_path: Path) -> None:
    """approve 后若会话定为 NEEDS_MANUAL_CHECK，报告同样应可被会话视图查到。"""

    service = _service(tmp_path)
    started = service.start(job_id="job-test0001", job=service.recall_service.job)

    published = service.report_service.publish(
        thread_id=started["thread_id"],
        job_id="job-test0001",
        job=service.recall_service.job,
        draft=started["draft"],
    )

    view = service.get_session(started["thread_id"])

    assert view["status"] == "AWAITING_REVIEW"  # 尚未走 approve，状态不是 FINALIZED
    assert view["report_id"] == published["report_id"]
