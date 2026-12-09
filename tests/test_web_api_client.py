"""P5 前端 HTTP 客户端单测：全部打桩，不联网、不起服务。"""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None, *, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, responses: list[FakeResponse] | None = None, *, raise_exc: Exception | None = None) -> None:
        self.responses = list(responses or [])
        self.raise_exc = raise_exc
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, *, timeout=None, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": method, "url": url, "timeout": timeout, "kwargs": kwargs})
        if self.raise_exc:
            raise self.raise_exc
        if not self.responses:
            return FakeResponse(200, {"ok": True})
        return self.responses.pop(0)


def _api(session: FakeSession, base: str = "http://127.0.0.1:8080") -> MatchApi:
    return MatchApi(base, session=session, config=WebConfig(api_base_url=base))


def test_healthz_returns_payload() -> None:
    session = FakeSession([FakeResponse(200, {"status": "ok", "version": "0.1.0", "mock_llm": False})])

    health = _api(session).healthz()

    assert health["status"] == "ok"
    assert session.calls[0]["url"] == "http://127.0.0.1:8080/healthz"


def test_backend_error_is_translated_with_hint_and_violations() -> None:
    payload = {
        "error": {
            "code": "CONTRACT_VALIDATION_FAILED",
            "message": "candidate 不符合契约",
            "details": {"violations": ["basic.company: '' should be non-empty", "claims.0.evidences: bad"]},
        }
    }
    session = FakeSession([FakeResponse(422, payload)])

    with pytest.raises(ApiError) as exc:
        _api(session).ingest_job({"job_id": "job-x", "basic": {}, "requirements": []})

    error = exc.value
    assert error.status_code == 422
    assert error.code == "CONTRACT_VALIDATION_FAILED"
    assert "契约" in (error.hint or "")
    assert "basic.company" in error.user_text()


def test_connection_error_hints_startup_order() -> None:
    session = FakeSession(raise_exc=requests.ConnectionError("boom"))

    with pytest.raises(ApiError) as exc:
        _api(session).healthz()

    assert "连不上后端" in exc.value.message
    assert "uvicorn" in (exc.value.hint or "")


def test_timeout_error_is_reported() -> None:
    session = FakeSession(raise_exc=requests.Timeout("slow"))

    with pytest.raises(ApiError) as exc:
        _api(session).recall(job={"job_id": "job-x"}, job_id="job-x")

    assert "超时" in exc.value.message


def test_review_rejects_unknown_decision_locally() -> None:
    session = FakeSession()

    with pytest.raises(ValueError):
        _api(session).review("thread-abc123", "reject")

    assert session.calls == []


def test_ingest_resume_posts_multipart_with_filename() -> None:
    session = FakeSession([FakeResponse(200, {"candidate_id": "cand-abc"})])

    _api(session).ingest_resume("resume.pdf", b"%PDF-1.4 demo")

    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/resumes/ingest")
    assert call["kwargs"]["files"]["file"][0] == "resume.pdf"


def test_recall_and_analyze_body_shape() -> None:
    job = {"job_id": "job-x", "basic": {"title": "t"}, "requirements": []}
    session = FakeSession([FakeResponse(200, {"candidates": []}), FakeResponse(200, {"thread_id": "thread-1"})])
    api = _api(session)

    api.recall(job=job, job_id="job-x", limit=5)
    api.analyze("job-x", job=job, limit=5, eval_top_n=2)

    recall_call, analyze_call = session.calls
    assert recall_call["kwargs"]["json"]["limit"] == 5
    assert recall_call["kwargs"]["json"]["job"]["job_id"] == "job-x"
    assert analyze_call["url"].endswith("/match/analyze/job-x")
    assert analyze_call["kwargs"]["json"]["eval_top_n"] == 2


def test_report_list_passes_query_params() -> None:
    session = FakeSession([FakeResponse(200, {"reports": []})])

    _api(session).reports("job-live-0001", limit=3)

    call = session.calls[0]
    assert call["kwargs"]["params"] == {"job_id": "job-live-0001", "limit": 3}


def test_qdrant_summary_counts_points() -> None:
    session = FakeSession(
        [
            FakeResponse(200, {"result": {"collections": [{"name": "candidates_v1"}, {"name": "jobs_v1"}]}}),
            FakeResponse(200, {"result": {"points_count": 3}}),
            FakeResponse(200, {"result": {"points_count": 1}}),
        ]
    )

    summary = _api(session).qdrant_summary()

    assert summary["collections"] == {"candidates_v1": 3, "jobs_v1": 1}


def test_qdrant_unavailable_maps_to_api_error() -> None:
    session = FakeSession(raise_exc=requests.ConnectionError("refused"))

    with pytest.raises(ApiError) as exc:
        _api(session).qdrant_summary()

    assert "Qdrant 连不上" in exc.value.message


def test_ollama_status_detects_model_and_probe_dims() -> None:
    session = FakeSession(
        [
            FakeResponse(200, {"models": [{"name": "bge-m3:latest"}, {"name": "qwen:7b"}]}),
            FakeResponse(200, {"data": [{"embedding": [0.0] * 1024}]}),
        ]
    )
    api = _api(session)

    status = api.ollama_status()
    probe = api.embedding_probe()

    assert status["installed"] is True
    assert probe["dims"] == [1024]
    assert json.dumps(probe, ensure_ascii=False)


# ---------- P10 账号生命周期：三个 PATCH 的路径与体积 ----------
def test_change_password_patches_auth_password() -> None:
    session = FakeSession([FakeResponse(200, {"must_relogin": True})])

    _api(session).change_password("old-pass", "new-pass-123")

    call = session.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"].endswith("/auth/password")
    assert call["kwargs"]["json"] == {"old_password": "old-pass", "new_password": "new-pass-123"}


def test_wrong_old_password_surfaces_as_400_not_401() -> None:
    """旧密码错必须是 400：401 会触发前端的「登录过期」把用户踢回登录页。"""
    payload = {"error": {"code": "PASSWORD_MISMATCH", "message": "旧密码不正确", "details": {}}}
    session = FakeSession([FakeResponse(400, payload)])

    with pytest.raises(ApiError) as exc:
        _api(session).change_password("typo", "new-pass-123")

    assert exc.value.status_code == 400
    assert exc.value.code == "PASSWORD_MISMATCH"


def test_reset_password_omits_body_when_no_password_given() -> None:
    session = FakeSession(
        [FakeResponse(200, {"password": "Xk3pQ7zt", "user": {"id": 2, "username": "bob"}})]
    )
    body = _api(session).reset_user_password(2)

    call = session.calls[0]
    assert call["url"].endswith("/users/2/reset_password")
    assert call["kwargs"]["json"] == {}
    assert len(body["password"]) == 8


def test_reset_password_sends_explicit_password() -> None:
    session = FakeSession([FakeResponse(200, {"password": "handover9988"})])

    _api(session).reset_user_password(7, "handover9988")

    assert session.calls[0]["kwargs"]["json"] == {"new_password": "handover9988"}


def test_update_profile_patches_display_name() -> None:
    session = FakeSession([FakeResponse(200, {"user": {"id": 3, "display_name": "王五"}})])

    _api(session).update_profile(3, "王五")

    call = session.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"].endswith("/users/3/profile")
    assert call["kwargs"]["json"] == {"display_name": "王五"}
