"""召回接口 HTTP 契约：200/422、契约自校验、自由文本模式（mock-qdrant，零网络）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.clients.embedding import MockEmbedding
from app.clients.llm import MockLLM
from app.config import get_settings
from app.contracts import validate_recall_response
from app.match.recall import RecallService
from tests.utils.fake_store import FakeSearcher, chunk, hit

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_JOB: dict[str, Any] = json.loads(
    (ROOT / "examples" / "sample_job.json").read_text(encoding="utf-8")
)


@pytest.fixture()
def searcher_client(monkeypatch):
    """把 /match/recall 的服务替换成"替身检索 + Mock 向量/LLM"。"""
    searcher = FakeSearcher(
        hits_by_vector={
            "skill_vec": [hit("cand-a", 0.92), hit("cand-b", 0.80)],
            "capability_vec": [hit("cand-a", 0.88)],
        },
        chunk_hits=[chunk("cand-a", 0, 0.9, text="负责 Python 服务端模块设计与实现")],
    )
    service = RecallService(
        store=searcher,
        embedding=MockEmbedding(),
        llm=MockLLM(),
        settings=get_settings(),
    )
    monkeypatch.setattr("app.api.routes.get_recall_service", lambda: service)
    return searcher


def test_recall_with_structured_job(searcher_client, client) -> None:
    response = client.post("/match/recall", json={"job": SAMPLE_JOB})
    assert response.status_code == 200, response.text

    body = response.json()
    validate_recall_response(body)  # 响应必须自身符合契约
    assert body["query"]["job_id"] == SAMPLE_JOB["job_id"]
    assert body["query"]["vectors"] == [
        "skill_vec",
        "capability_vec",
        "responsibility_vec",
        "summary_vec",
    ]
    assert body["filter"]["pushed_down"] is True
    assert body["candidates"][0]["candidate_id"] == "cand-a"
    assert body["candidates"][0]["chunks"][0]["chunk_id"] == "cand-a-c0"
    assert body["stats"]["per_vector_hits"]["skill_vec"] == 2


def test_recall_with_free_text_job(searcher_client, client) -> None:
    response = client.post(
        "/match/recall",
        json={"job_text": "示例公司招聘后端工程师，要求 2 年以上 Python 与 Qdrant 经验。"},
    )
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["query"]["job_id"].startswith("job-")
    validate_recall_response(body)


def test_recall_request_overrides_are_applied(searcher_client, client) -> None:
    response = client.post(
        "/match/recall",
        json={"job": SAMPLE_JOB, "top_k_per_vector": 7, "rrf_k": 10, "limit": 1},
    )
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["query"]["top_k_per_vector"] == 7
    assert body["query"]["rrf_k"] == 10
    assert body["query"]["limit"] == 1
    assert len(body["candidates"]) == 1
    assert all(call["limit"] == 7 for call in searcher_client.calls)


def test_recall_without_job_or_text_returns_422(searcher_client, client) -> None:
    response = client.post("/match/recall", json={"limit": 5})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BAD_REQUEST"


def test_recall_with_invalid_job_returns_422(searcher_client, client) -> None:
    response = client.post("/match/recall", json={"job": {"job_id": "job-x"}})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONTRACT_VALIDATION_FAILED"


def test_recall_rejects_bad_rrf_k(searcher_client, client) -> None:
    """参数越界走 pydantic 校验（422 VALIDATION_ERROR），不进入业务层。"""
    response = client.post("/match/recall", json={"job": SAMPLE_JOB, "rrf_k": 0})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_recall_no_hits_is_200_and_explained(monkeypatch, client) -> None:
    service = RecallService(
        store=FakeSearcher(),
        embedding=MockEmbedding(),
        llm=MockLLM(),
        settings=get_settings(),
    )
    monkeypatch.setattr("app.api.routes.get_recall_service", lambda: service)

    response = client.post("/match/recall", json={"job": SAMPLE_JOB})
    assert response.status_code == 200
    body = response.json()
    assert body["candidates"] == []
    assert body["stats"]["degraded_reason"] == "NO_HITS"
