"""HTTP 契约：422 语义错误、上传校验、入库编排（Qdrant 用替身，不依赖服务）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.clients.embedding import MockEmbedding
from app.clients.llm import MockLLM
from app.config import get_settings
from app.ingest.pipeline import IngestPipeline
from tests.utils.fake_store import FakeStore
from tests.utils.pdf_factory import make_pdf

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_JOB = json.loads((ROOT / "examples" / "sample_job.json").read_text(encoding="utf-8"))

LONG_TEXT = "Chen Siyuan - Backend Engineer\n" + "\n".join(
    f"Line {i}: built services with Python, FastAPI and Qdrant for recruiting." for i in range(8)
)


@pytest.fixture()
def fake_pipeline(monkeypatch):
    store = FakeStore()
    pipeline = IngestPipeline(
        llm=MockLLM(), embedding=MockEmbedding(), store=store, settings=get_settings()
    )
    monkeypatch.setattr("app.api.routes.get_pipeline", lambda: pipeline)
    return pipeline, store


def _upload(client, name: str, content: bytes):
    return client.post(
        "/resumes/parse", files={"file": (name, content, "application/pdf")}
    )


def test_healthz(client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["mock_llm"] is True


def test_parse_scanned_pdf_returns_422(client) -> None:
    response = _upload(client, "scan.pdf", make_pdf(""))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PDF_EMPTY"


def test_parse_short_pdf_returns_422_scanned(client) -> None:
    response = _upload(client, "scan.pdf", make_pdf("Hi"))
    assert response.status_code == 422
    payload = response.json()["error"]
    assert payload["code"] == "PDF_SCANNED"
    assert payload["details"]["extracted_chars"] == 2


def test_parse_unsupported_type_returns_415(client) -> None:
    response = client.post(
        "/resumes/parse", files={"file": ("resume.txt", b"plain text", "text/plain")}
    )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_parse_valid_pdf_returns_candidate_and_chunks(client) -> None:
    response = _upload(client, "resume.pdf", make_pdf(LONG_TEXT))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["candidate_id"].startswith("cand-")
    assert body["candidate"]["candidate_id"] == body["candidate_id"]
    assert body["text_chars"] > 50
    assert len(body["chunks"]) >= 1
    first = body["chunks"][0]
    assert first["chunk_id"].startswith(body["candidate_id"])


def test_ingest_resume_writes_profile_project_and_chunks(client, fake_pipeline) -> None:
    pipeline, store = fake_pipeline
    response = client.post(
        "/resumes/ingest", files={"file": ("resume.pdf", make_pdf(LONG_TEXT), "application/pdf")}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert store.ensured is True
    assert body["points_indexed"] == len(store.candidates)
    # Mock 候选人只有 1 个项目 -> 1 profile + 1 project
    assert body["points_indexed"] == 2
    # P2 起：同一份简历的分块另写 chunks 集合（供召回带片段引用）
    assert body["chunks_indexed"] == len(store.chunks) == body["chunks"]
    assert all(p.payload["vector_kind"] == "chunk" for p in store.chunks)
    assert set(body["named_vectors"]) == {
        "skill_vec",
        "capability_vec",
        "project_vec",
        "experience_vec",
        "summary_vec",
    }


def test_ingest_job_ok(client, fake_pipeline) -> None:
    _, store = fake_pipeline
    response = client.post("/jobs/ingest", json=SAMPLE_JOB)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["job_id"] == SAMPLE_JOB["job_id"]
    assert body["points_indexed"] == 1
    assert body["chunks_indexed"] >= 1
    assert len(store.jobs) == 1
    assert all(p.payload["doc_kind"] == "job" for p in store.chunks)


def test_ingest_invalid_job_returns_422(client, fake_pipeline) -> None:
    """既不是完整 job、也没有 job_text：语义 422，且不落库。"""
    _, store = fake_pipeline
    response = client.post("/jobs/ingest", json={"job_id": "job-x"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BAD_REQUEST"
    assert store.jobs == []


def test_ingest_job_with_bad_contract_returns_422(client, fake_pipeline) -> None:
    """形似 job 但缺 required 字段：交给 schema 拦下，错误码 CONTRACT_VALIDATION_FAILED。"""
    response = client.post(
        "/jobs/ingest",
        json={"job_id": "job-x", "basic": {"title": "t"}, "requirements": []},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONTRACT_VALIDATION_FAILED"


def test_ingest_job_from_free_text(client, fake_pipeline) -> None:
    """P2 悬置任务①：自由文本 JD 走 LLM 结构化后入库。"""
    _, store = fake_pipeline
    response = client.post(
        "/jobs/ingest",
        json={"job_text": "示例公司招聘后端工程师，要求 2 年以上 Python 与 Qdrant 经验。"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["parsed_from_text"] is True
    assert body["job_id"].startswith("job-")
    assert len(store.jobs) == 1


def test_parse_job_endpoint_returns_structured_job(client, fake_pipeline) -> None:
    response = client.post(
        "/jobs/parse",
        json={"job_text": "示例公司招聘后端工程师，要求 2 年以上 Python 经验。"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["parsed_from_text"] is True
    assert body["job"]["hard_filters"]["pushdown_targets"]["cities"] == "payload.basic.city"


def test_evidence_verify_endpoint_success(client) -> None:
    text = "2017.09-2021.06 合肥工业大学 计算机科学与技术 工学学士"
    quote = "合肥工业大学"
    start = text.index(quote)
    response = client.post(
        "/evidence/verify",
        json={
            "chunk_text": text,
            "evidence": {"quote": quote, "start_offset": start, "end_offset": start + len(quote)},
        },
    )
    assert response.status_code == 200
    assert response.json()["verified"] is True
    assert response.json()["reason"] == "OK"


def test_evidence_verify_endpoint_failure(client) -> None:
    text = "abcdef"
    response = client.post(
        "/evidence/verify",
        json={"chunk_text": text, "evidence": {"quote": "zzz", "start_offset": 0, "end_offset": 3}},
    )
    assert response.status_code == 200
    assert response.json()["verified"] is False
    assert response.json()["reason"] == "QUOTE_NOT_MATCHED"
