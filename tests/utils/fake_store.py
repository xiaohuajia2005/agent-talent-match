"""测试用替身：Qdrant 写入替身 + 召回检索替身（mock-qdrant，零网络）。"""

from __future__ import annotations

from typing import Any, Sequence

from app.ingest.qdrant_store import SearchHit


class FakeStore:
    """Qdrant 写入面替身：只记录调用，不做 IO。"""

    def __init__(
        self,
        *,
        collection_candidates: str = "test_candidates",
        collection_jobs: str = "test_jobs",
        collection_chunks: str = "test_chunks",
    ) -> None:
        self.collection_candidates = collection_candidates
        self.collection_jobs = collection_jobs
        self.collection_chunks = collection_chunks
        self.ensured = False
        self.candidates: list = []
        self.jobs: list = []
        self.chunks: list = []

    def ensure_collections(self) -> None:
        self.ensured = True

    def ensure_payload_indexes(self) -> None:  # 替身不需要索引
        return None

    def upsert_candidates(self, points):
        self.candidates.extend(points)
        return len(points)

    def upsert_jobs(self, points):
        self.jobs.extend(points)
        return len(points)

    def upsert_chunks(self, points):
        self.chunks.extend(points)
        return len(points)


def hit(
    doc_id: str,
    score: float,
    *,
    point_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> SearchHit:
    """构造一条候选人命中；payload 默认补齐硬过滤字段。"""
    base = {
        "doc_id": doc_id,
        "doc_kind": "candidate",
        "basic": {"city": "合肥", "years_experience": 3.0},
        "education_degrees": ["BACHELOR"],
        "skill_names": ["Python"],
        "title": "后端工程师",
    }
    if payload:
        base.update(payload)
    return SearchHit(point_id=point_id or f"{doc_id}-profile", score=score, payload=base)


def chunk(
    doc_id: str,
    chunk_index: int,
    score: float,
    *,
    text: str | None = None,
    start: int = 0,
    end: int = 120,
) -> SearchHit:
    return SearchHit(
        point_id=f"{doc_id}-chunk-{chunk_index}",
        score=score,
        payload={
            "doc_id": doc_id,
            "doc_kind": "candidate",
            "vector_kind": "chunk",
            "chunk_id": f"{doc_id}-c{chunk_index}",
            "chunk_index": chunk_index,
            "chunk_text": text or f"{doc_id} 的第 {chunk_index} 段原文",
            "start_offset": start,
            "end_offset": end,
        },
    )


class FakeSearcher:
    """召回检索替身：按通道返回预置命中，并记录每次调用的 filter。"""

    def __init__(
        self,
        hits_by_vector: dict[str, list[SearchHit]] | None = None,
        chunk_hits: list[SearchHit] | None = None,
        *,
        collection_candidates: str = "fake_candidates",
    ) -> None:
        self.collection_candidates = collection_candidates
        self.hits_by_vector = hits_by_vector or {}
        self.chunk_hits = chunk_hits or []
        self.calls: list[dict[str, Any]] = []
        self.chunk_calls: list[dict[str, Any]] = []

    def search_candidates(
        self,
        *,
        vector_name: str,
        query_vector: Sequence[float],
        query_filter: Any,
        limit: int,
    ) -> list[SearchHit]:
        self.calls.append(
            {"vector": vector_name, "limit": limit, "filter": query_filter}
        )
        hits = sorted(
            self.hits_by_vector.get(vector_name, []), key=lambda h: -h.score
        )
        return hits[:limit]

    def search_chunks(
        self,
        *,
        query_vector: Sequence[float],
        doc_ids: Sequence[str],
        limit: int,
    ) -> list[SearchHit]:
        allowed = set(doc_ids)
        self.chunk_calls.append({"doc_ids": list(doc_ids), "limit": limit})
        # 真实 Qdrant 按相似度降序返回并按 limit 截断，替身保持同样语义
        hits = sorted(
            [h for h in self.chunk_hits if h.doc_id in allowed], key=lambda h: -h.score
        )
        return hits[:limit]
