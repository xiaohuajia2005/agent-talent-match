"""P4 报告查询接口单测：approve 落库后两个 GET 可用，错误码符合契约。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent.checkpointer import build_checkpointer
from app.agent.graph import build_match_graph
from app.agent.service import MatchAgentService
from app.api import routes
from app.clients.llm import MockLLM
from app.config import Settings
from app.main import app
from app.report.service import ReportService
from app.report.store import ReportStore
from tests.utils.agent_fixtures import FakeRecallService, build_job, evidence, met_evaluation


def _settings() -> Settings:
    return Settings(langgraph_checkpoint_backend="memory", match_max_retries=2)


@pytest.fixture()
def report_service(tmp_path: Path) -> ReportService:
    return ReportService(store=ReportStore(tmp_path / "app.sqlite"), settings=_settings())


@pytest.fixture()
def agent_service(report_service: ReportService) -> MatchAgentService:
    settings = _settings()
    graph = build_match_graph(
        checkpointer=build_checkpointer(settings, in_memory=True),
        llm=MockLLM(evaluation_payload=met_evaluation()),
        settings=settings,
    )
    return MatchAgentService(
        graph=graph,
        recall_service=FakeRecallService(),
        settings=settings,
        report_service=report_service,
    )


@pytest.fixture()
def report_client(
    agent_service: MatchAgentService,
    report_service: ReportService,
    monkeypatch: pytest.MonkeyPatch,
    admin_headers: dict[str, str],
) -> TestClient:
    routes.get_agent_service.cache_clear()
    routes.get_report_service.cache_clear()
    monkeypatch.setattr(routes, "get_agent_service", lambda: agent_service)
    monkeypatch.setattr(routes, "get_report_service", lambda: report_service)
    return TestClient(app, headers=admin_headers)


def _approve(client: TestClient) -> dict:
    started = client.post(
        "/match/analyze/job-test0001", json={"schema_version": "1.0", "job": build_job()}
    )
    assert started.status_code == 200, started.text
    reviewed = client.post(
        f"/match/review/{started.json()['thread_id']}", json={"decision": "approve"}
    )
    assert reviewed.status_code == 200, reviewed.text
    return reviewed.json()


def test_approve_then_read_report(report_client: TestClient) -> None:
    approved = _approve(report_client)
    report_id = approved["report_id"]

    detail = report_client.get(f"/match/reports/{report_id}")

    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["report_id"] == report_id
    assert body["thread_id"] == approved["thread_id"]
    assert body["approval_status"] == "APPROVED"
    assert body["scoring"]["formula"] == "weighted_average_v1"
    assert body["candidates"][0]["requirement_scores"][0]["evidences"][0]["verified"] is True

    listing = report_client.get("/match/reports", params={"job_id": "job-test0001"})
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["job_id"] == "job-test0001"
    assert payload["count"] == 1
    assert payload["limit"] == _settings().report_list_default_limit
    assert payload["reports"][0]["report_id"] == report_id


def test_report_list_respects_limit(report_client: TestClient, report_service: ReportService) -> None:
    job = build_job()
    verified = evidence()
    verified.update(
        {"verified": True, "verifier": "exact-match-v1", "verified_at": "2026-12-05T00:00:00+00:00"}
    )
    draft = {
        "candidates": [
            {
                "candidate_id": "cand-0001",
                "requirement_verdicts": [
                    {"requirement_id": "req-001", "verdict": "MET", "rationale": "", "evidences": [verified]},
                    {"requirement_id": "req-002", "verdict": "UNKNOWN", "rationale": "", "evidences": []},
                ],
            }
        ]
    }
    for thread, approved_at in (
        ("thread-old00001", "2026-12-01T00:00:00+00:00"),
        ("thread-new00001", "2026-12-05T00:00:00+00:00"),
    ):
        report_service.publish(
            thread_id=thread, job_id=job["job_id"], job=job, draft=draft, approved_at=approved_at
        )

    response = report_client.get("/match/reports", params={"job_id": job["job_id"], "limit": 1})

    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 1
    assert body["count"] == 1
    assert body["reports"][0]["thread_id"] == "thread-new00001"

    limited = report_client.get("/match/reports", params={"job_id": job["job_id"], "limit": 0})
    assert limited.status_code == 422


def test_unknown_report_is_404(report_client: TestClient) -> None:
    response = report_client.get("/match/reports/rep-00000000dead")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REPORT_NOT_FOUND"


def test_bad_report_id_is_422(report_client: TestClient) -> None:
    response = report_client.get("/match/reports/not-a-report")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_list_requires_job_id(report_client: TestClient) -> None:
    response = report_client.get("/match/reports")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_list_rejects_bad_job_id(report_client: TestClient) -> None:
    response = report_client.get("/match/reports", params={"job_id": "nope"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_openapi_lists_report_paths() -> None:
    paths = app.openapi()["paths"]
    assert "/match/reports/{report_id}" in paths
    assert "/match/reports" in paths
