"""集成测试：需要真实 Qdrant。默认跳过，设置 RUN_QDRANT_INTEGRATION=1 才执行。

    docker compose up -d
    $env:RUN_QDRANT_INTEGRATION=1
    .venv\\Scripts\\python.exe -m pytest tests/integration -v
"""

from __future__ import annotations

import os
import uuid

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct

from app.clients.embedding import MockEmbedding
from app.ingest.vectors import CANDIDATE_PROFILE_VECTORS
from app.clients.embedding import CONTRACT_DIM

RUN = os.getenv("RUN_QDRANT_INTEGRATION") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="需要真实 Qdrant，设置 RUN_QDRANT_INTEGRATION=1")

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")


@pytest.fixture()
def collection():
    client = QdrantClient(url=QDRANT_URL, timeout=10)
    name = f"it_{uuid.uuid4().hex[:8]}"
    from qdrant_client.models import Distance, VectorParams

    client.create_collection(
        collection_name=name,
        vectors_config={
            v: VectorParams(size=CONTRACT_DIM, distance=Distance.COSINE)
            for v in CANDIDATE_PROFILE_VECTORS
        },
    )
    yield client, name
    client.delete_collection(name)
    client.close()


def _point(doc_id: str, city: str, years: float, text: str) -> PointStruct:
    emb = MockEmbedding()
    vec = emb.embed_texts([text])[0]
    return PointStruct(
        id=str(uuid.uuid4()),
        vector={name: vec for name in CANDIDATE_PROFILE_VECTORS},
        payload={
            "doc_id": doc_id,
            "basic": {"city": city, "years_experience": years},
            "education_degrees": ["BACHELOR"],
            "skill_names": ["Python"],
        },
    )


def _search(client, name, vector, query_filter):
    if hasattr(client, "query_points"):
        response = client.query_points(
            collection_name=name,
            query=vector,
            using="skill_vec",
            query_filter=query_filter,
            limit=10,
        )
        return [p.payload["doc_id"] for p in response.points]
    response = client.search(  # 旧版本回退
        collection_name=name,
        query_vector=("skill_vec", vector),
        query_filter=query_filter,
        limit=10,
    )
    return [p.payload["doc_id"] for p in response]


def test_hard_filter_is_applied_by_qdrant(collection) -> None:
    from app.ingest.qdrant_store import build_candidate_filter

    client, name = collection
    query_vec = MockEmbedding().embed_texts(["Python backend"])[0]

    client.upsert(
        collection_name=name,
        points=[
            _point("cand-hz", "杭州", 5, "Python 后端 杭州"),
            _point("cand-hf", "合肥", 2, "Python 后端 合肥"),
            _point("cand-sh", "上海", 7, "Python 后端 上海"),
        ],
        wait=True,
    )

    query_filter = build_candidate_filter({"cities": ["杭州", "上海"], "min_years": 3})
    hits = _search(client, name, query_vec, query_filter)

    assert "cand-hf" not in hits, "合肥不应命中：城市被硬过滤"
    assert set(hits) <= {"cand-hz", "cand-sh"}
