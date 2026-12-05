"""集成测试：真实 Qdrant 上验证"硬过滤由 Qdrant 执行 + 召回带片段引用"。

需要容器：
    docker compose up -d
    $env:RUN_QDRANT_INTEGRATION=1
    .venv\\Scripts\\python.exe -m pytest tests/integration -v
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from qdrant_client import QdrantClient

from app.clients.embedding import MockEmbedding
from app.clients.llm import MockLLM
from app.config import get_settings
from app.ingest.chunker import chunk_document
from app.ingest.qdrant_store import QdrantStore
from app.ingest.vectors import (
    CANDIDATE_PROFILE_VECTORS,
    build_candidate_points,
    build_chunk_points,
    candidate_vector_texts,
)
from app.match.recall import QdrantCandidateSearcher, RecallService

RUN = os.getenv("RUN_QDRANT_INTEGRATION") == "1"
pytestmark = pytest.mark.skipif(
    not RUN, reason="需要真实 Qdrant，设置 RUN_QDRANT_INTEGRATION=1"
)

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
ROOT = Path(__file__).resolve().parents[2]
SAMPLE_JOB: dict[str, Any] = json.loads(
    (ROOT / "examples" / "sample_job.json").read_text(encoding="utf-8")
)


def _candidate(cand_id: str, city: str, years: float, resume_text: str) -> dict[str, Any]:
    return {
        "candidate_id": cand_id,
        "basic": {
            "name": cand_id,
            "target_title": "后端工程师",
            "city": city,
            "years_experience": years,
            "education": [{"degree": "BACHELOR", "school": "示例大学", "major": "计算机"}],
        },
        "skills": [{"name": "Python", "level": "ADVANCED", "years": years}],
        "experiences": [],
        "projects": [],
        "claims": [],
        "meta": {"source_file": f"{cand_id}.pdf"},
    }


@pytest.fixture()
def store():
    client = QdrantClient(url=QDRANT_URL, timeout=10)
    suffix = uuid.uuid4().hex[:8]
    store = QdrantStore(
        client,
        collection_candidates=f"it_cand_{suffix}",
        collection_jobs=f"it_jobs_{suffix}",
        collection_chunks=f"it_chunks_{suffix}",
    )
    store.ensure_collections()
    yield store
    for name in (store.collection_candidates, store.collection_jobs, store.collection_chunks):
        client.delete_collection(name)
    client.close()


def _index(store: QdrantStore, candidate: dict[str, Any], resume_text: str) -> None:
    embedding = MockEmbedding()
    texts = candidate_vector_texts(candidate)
    ordered = [texts[name] for name in CANDIDATE_PROFILE_VECTORS]
    vectors = embedding.embed_texts(ordered)
    profile_vectors = {name: vectors[i] for i, name in enumerate(CANDIDATE_PROFILE_VECTORS)}

    points = build_candidate_points(
        candidate,
        profile_vectors=profile_vectors,
        project_vectors={},
        chunker_version="chunker-test",
    )
    chunks = chunk_document(candidate["candidate_id"], resume_text, max_chars=200, overlap_chars=20)
    chunk_points = build_chunk_points(
        doc_id=candidate["candidate_id"],
        doc_kind="candidate",
        chunks=chunks,
        vectors=embedding.embed_texts([c.text for c in chunks]),
        basic=candidate["basic"],
        degrees=["BACHELOR"],
        skills=["Python"],
        chunker_version="chunker-test",
        source_file=f"{candidate['candidate_id']}.pdf",
        title="后端工程师",
    )

    store.upsert_candidates(points)
    store.upsert_chunks(chunk_points)


def test_hard_filter_and_chunks_on_real_qdrant(store) -> None:
    resume = (
        "陈思远 后端工程师，5 年 Python 服务端开发经验。"
        "负责向量检索服务与多路召回链路，熟悉 FastAPI、Qdrant。"
    )
    _index(store, _candidate("cand-hz", "杭州", 5.0, resume), resume)
    _index(store, _candidate("cand-sh", "上海", 7.0, resume), resume)
    _index(store, _candidate("cand-hf", "合肥", 2.0, resume), resume)  # 城市可，但年限不够
    _index(store, _candidate("cand-bj", "北京", 9.0, resume), resume)  # 城市不在白名单

    service = RecallService(
        store=QdrantCandidateSearcher(store),
        embedding=MockEmbedding(),
        llm=MockLLM(),
        settings=get_settings(),
    )
    params = service.build_params(
        job=SAMPLE_JOB, job_text=None, job_id=None, top_k_per_vector=10, limit=10
    )
    result = service.recall(params)

    ids = {c["candidate_id"] for c in result["candidates"]}
    # sample_job 的 hard_filters：cities=[杭州,上海,合肥]、min_years=3、must_have_skills=[Python]
    assert ids == {"cand-hz", "cand-sh"}, f"硬过滤未在 Qdrant 生效，实际命中 {ids}"
    assert "cand-hf" not in ids, "min_years=3，2 年候选人不应命中"
    assert "cand-bj" not in ids, "北京不在城市白名单"

    first = result["candidates"][0]
    assert first["chunks"], "召回必须附带 chunk 引用"
    assert first["chunks"][0]["chunk_id"].startswith(first["candidate_id"])
    assert first["chunks"][0]["quote"].strip()
    assert first["chunks"][0]["end_offset"] > first["chunks"][0]["start_offset"]
