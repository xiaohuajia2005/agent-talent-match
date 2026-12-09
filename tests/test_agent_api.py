"""HTTP 层单测：三个精判接口的状态码与错误码（服务层用内存 checkpointer）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agent.checkpointer import build_checkpointer
from app.agent.graph import build_match_graph
from app.agent.service import MatchAgentService
from app.api import routes
from app.clients.llm import MockLLM
from app.config import Settings
from app.main import app
from tests.utils.agent_fixtures import FakeRecallService, build_job, met_evaluation


@pytest.fixture()
def agent_service() -> MatchAgentService:
    settings = Settings(langgraph_checkpoint_backend="memory", match_max_retries=2)
    graph = build_match_graph(
        checkpointer=build_checkpointer(settings, in_memory=True),
        llm=MockLLM(evaluation_payload=met_evaluation()),
        settings=settings,
    )
    return MatchAgentService(
        graph=graph,
        recall_service=FakeRecallService(),
        settings=settings,
    )


@pytest.fixture()
def agent_client(
    agent_service: MatchAgentService,
    monkeypatch: pytest.MonkeyPatch,
    admin_headers: dict[str, str],
) -> TestClient:
    routes.get_agent_service.cache_clear()
    monkeypatch.setattr(routes, "get_agent_service", lambda: agent_service)
    return TestClient(app, headers=admin_headers)


def _start(client: TestClient) -> dict:
    response = client.post(
        "/match/analyze/job-test0001",
        json={"schema_version": "1.0", "job": build_job()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_analyze_returns_awaiting_review(agent_client: TestClient) -> None:
    body = _start(agent_client)

    assert body["status"] == "AWAITING_REVIEW"
    assert body["next"] == ["human_review"]
    assert body["draft"]["stats"]["MET"] == 1
    assert body["thread_id"].startswith("thread-")


def test_analyze_requires_job_or_job_text(agent_client: TestClient) -> None:
    response = agent_client.post("/match/analyze/job-test0001", json={"schema_version": "1.0"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BAD_REQUEST"


def test_analyze_rejects_bad_job_id_format(agent_client: TestClient) -> None:
    response = agent_client.post("/match/analyze/not-a-job", json={"job": build_job()})
    assert response.status_code == 422


def test_get_session_returns_draft(agent_client: TestClient) -> None:
    started = _start(agent_client)

    response = agent_client.get(f"/match/sessions/{started['thread_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["thread_id"] == started["thread_id"]
    assert body["status"] == "AWAITING_REVIEW"
    assert body["draft"]["candidates"][0]["candidate_id"] == "cand-test0001"


def test_get_unknown_session_is_404(agent_client: TestClient) -> None:
    response = agent_client.get("/match/sessions/thread-notexist01")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_review_approve_flow(agent_client: TestClient) -> None:
    started = _start(agent_client)

    response = agent_client.post(
        f"/match/review/{started['thread_id']}", json={"decision": "approve"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "FINALIZED"
    assert body["next"] == []


def test_review_re_evaluate_needs_feedback(agent_client: TestClient) -> None:
    started = _start(agent_client)

    response = agent_client.post(
        f"/match/review/{started['thread_id']}", json={"decision": "re_evaluate"}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BAD_REQUEST"


def test_review_re_evaluate_with_feedback(agent_client: TestClient) -> None:
    started = _start(agent_client)

    response = agent_client.post(
        f"/match/review/{started['thread_id']}",
        json={"decision": "re_evaluate", "feedback": "请复核第二段原文"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["retry_count"] == 1
    assert body["status"] == "AWAITING_REVIEW"


def test_review_on_finalized_session_is_409(agent_client: TestClient) -> None:
    started = _start(agent_client)
    agent_client.post(f"/match/review/{started['thread_id']}", json={"decision": "approve"})

    response = agent_client.post(
        f"/match/review/{started['thread_id']}", json={"decision": "approve"}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SESSION_NOT_PAUSED"


def test_review_unknown_session_is_404(agent_client: TestClient) -> None:
    response = agent_client.post(
        "/match/review/thread-notexist01", json={"decision": "approve"}
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_openapi_lists_three_new_paths() -> None:
    paths = app.openapi()["paths"]
    assert "/match/analyze/{job_id}" in paths
    assert "/match/sessions/{thread_id}" in paths
    assert "/match/review/{thread_id}" in paths
