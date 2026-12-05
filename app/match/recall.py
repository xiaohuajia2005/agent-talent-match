"""多路命名向量召回 + RRF 融合（ADR-0004 §2.1~§2.4）。

边界：
- 只负责"召回候选池"，不做精判、不打分档、不生成 MatchReport（P3 的事）；
- 硬过滤只由 build_candidate_filter() 构造 Filter 并下推，本模块**绝不**做 Python 后过滤；
- 每一路独立查询，保留原始相似度与通道内排名，RRF 分只用于排序。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

from app.clients.embedding import EmbeddingClient, build_embedding_client
from app.clients.llm import LLMClient, build_llm_client
from app.config import Settings, get_settings
from app.contracts import validate_job
from app.errors import AppError, ErrorCode
from app.ingest.jd_parser import parse_job
from app.ingest.qdrant_store import (
    QdrantStore,
    SearchHit,
    build_candidate_filter,
)
from app.ingest.vectors import JOB_VECTORS, job_vector_texts

logger = logging.getLogger(__name__)

# 岗位通道 → 候选人通道。唯一跨侧映射：职责对经历（ADR-0004 §2.1）
VECTOR_PAIRING: dict[str, str] = {
    "skill_vec": "skill_vec",
    "capability_vec": "capability_vec",
    "responsibility_vec": "experience_vec",
    "summary_vec": "summary_vec",
}

JOB_SIDE_VECTORS: tuple[str, ...] = tuple(JOB_VECTORS)


class CandidateSearcher(Protocol):
    """召回依赖的最小接口；QdrantStore 与测试替身都满足它（便于 mock-qdrant 单测）。"""

    collection_candidates: str

    def search_candidates(
        self,
        *,
        vector_name: str,
        query_vector: Sequence[float],
        query_filter: Any,
        limit: int,
    ) -> list[SearchHit]:
        ...

    def search_chunks(
        self,
        *,
        query_vector: Sequence[float],
        doc_ids: Sequence[str],
        limit: int,
    ) -> list[SearchHit]:
        ...


@dataclass
class RecallParams:
    """一次召回的规范化入参（已过契约校验，字段均为终值）。"""

    job: dict[str, Any]
    job_id: str
    top_k_per_vector: int = 50
    limit: int = 20
    rrf_k: int = 60
    include_chunks: bool = True
    chunks_per_candidate: int = 3


@dataclass
class MergedCandidate:
    """融合后的候选人：保留每路原始分数与排名，RRF 只用于排序。"""

    candidate_id: str
    rrf_score: float = 0.0
    vector_scores: dict[str, float] = field(default_factory=dict)
    vector_ranks: dict[str, int] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)
    chunks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def best_rank(self) -> int:
        return min(self.vector_ranks.values()) if self.vector_ranks else 10**6

    @property
    def vectors_matched(self) -> int:
        return len(self.vector_ranks)


def merge_rrf(
    hits_by_vector: Mapping[str, Sequence[SearchHit]],
    *,
    k: int,
) -> list[MergedCandidate]:
    """把各路命中融合成候选人列表。

    - 同一路内同一 candidate_id 只取最佳（列表中位置最靠前）的那条；
    - 同一 candidate_id 跨路合并，累加 1/(k+rank)；
    - 排序：RRF 降序 → 单路最佳排名升序 → candidate_id 升序（保证可复现）。
    """
    if k < 1:
        raise ValueError("rrf_k 必须 >= 1")

    merged: dict[str, MergedCandidate] = {}

    for vector_name, hits in hits_by_vector.items():
        seen_in_vector: set[str] = set()
        for position, hit in enumerate(hits, start=1):
            candidate_id = hit.doc_id
            if not candidate_id or candidate_id in seen_in_vector:
                continue
            seen_in_vector.add(candidate_id)

            candidate = merged.get(candidate_id)
            if candidate is None:
                candidate = MergedCandidate(candidate_id=candidate_id, payload=dict(hit.payload))
                merged[candidate_id] = candidate

            candidate.vector_scores[vector_name] = round(float(hit.score), 6)
            candidate.vector_ranks[vector_name] = position
            candidate.rrf_score += 1.0 / (k + position)

    for candidate in merged.values():
        candidate.rrf_score = round(candidate.rrf_score, 6)

    return sorted(
        merged.values(),
        key=lambda c: (-c.rrf_score, c.best_rank, c.candidate_id),
    )


def _auto_job_id(job_text: str) -> str:
    """同一段 JD 幂等：内容哈希决定 job_id，重复提交不会产生新点。"""
    return "job-" + hashlib.sha256(job_text.encode("utf-8")).hexdigest()[:10]


class QdrantCandidateSearcher:
    """把 QdrantStore 适配成 CandidateSearcher；片段检索失败降级为空，不影响召回（ADR-0004 §2.6）。"""

    def __init__(self, store: QdrantStore) -> None:
        self._store = store
        self.collection_candidates = store.collection_candidates

    def search_candidates(
        self,
        *,
        vector_name: str,
        query_vector: Sequence[float],
        query_filter: Any,
        limit: int,
    ) -> list[SearchHit]:
        return self._store.search_candidates(
            vector_name=vector_name,
            query_vector=query_vector,
            query_filter=query_filter,
            limit=limit,
        )

    def search_chunks(
        self,
        *,
        query_vector: Sequence[float],
        doc_ids: Sequence[str],
        limit: int,
    ) -> list[SearchHit]:
        try:
            return self._store.search_chunks(
                query_vector=query_vector, doc_ids=doc_ids, limit=limit
            )
        except AppError as exc:
            logger.warning("片段检索失败，降级为空片段：%s", exc.message)
            return []


class RecallService:
    """召回编排：入参规范化 → 四路检索 → RRF 融合 → 片段挂载。"""

    def __init__(
        self,
        *,
        store: CandidateSearcher,
        embedding: EmbeddingClient,
        llm: LLMClient,
        settings: Settings,
    ) -> None:
        self.store = store
        self.embedding = embedding
        self.llm = llm
        self.settings = settings

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "RecallService":
        settings = settings or get_settings()
        return cls(
            store=QdrantCandidateSearcher(QdrantStore.from_settings(settings)),
            embedding=build_embedding_client(settings),
            llm=build_llm_client(settings),
            settings=settings,
        )

    # ---------- 入参 ----------
    def resolve_job(
        self,
        *,
        job: dict[str, Any] | None,
        job_text: str | None,
        job_id: str | None,
    ) -> tuple[dict[str, Any], str]:
        """结构化 job 与自由文本 JD 二选一；返回 (合法 job, job_id)。

        job 优先级更高：两者同时提供时不再调用 LLM，避免同一请求付两次 token。
        """
        if job is not None:
            validate_job(job)
            return job, job_id or job["job_id"]

        if job_text and job_text.strip():
            resolved_id = job_id or _auto_job_id(job_text)
            parsed = parse_job(
                job_text,
                job_id=resolved_id,
                source="jd/inline",
                llm=self.llm,
                max_input_chars=self.settings.jd_max_input_chars,
            )
            return parsed, resolved_id

        raise AppError(
            ErrorCode.BAD_REQUEST,
            "请求必须提供 job（结构化岗位）或 job_text（自由文本 JD）之一",
            status_code=422,
            details={"fields": ["job", "job_text"]},
        )

    def build_params(
        self,
        *,
        job: dict[str, Any] | None,
        job_text: str | None,
        job_id: str | None,
        top_k_per_vector: int | None = None,
        limit: int | None = None,
        rrf_k: int | None = None,
        include_chunks: bool | None = None,
        chunks_per_candidate: int | None = None,
    ) -> RecallParams:
        """参数优先级：请求显式值 → .env 配置默认值；都会做上下界钳制。"""
        s = self.settings
        resolved_job, resolved_id = self.resolve_job(job=job, job_text=job_text, job_id=job_id)

        final_limit = min(
            limit if limit is not None else s.recall_limit,
            s.recall_max_limit,
        )
        final_top_k = top_k_per_vector if top_k_per_vector is not None else s.recall_top_k_per_vector

        return RecallParams(
            job=resolved_job,
            job_id=resolved_id,
            top_k_per_vector=max(1, min(200, final_top_k)),
            limit=max(1, final_limit),
            rrf_k=max(1, rrf_k if rrf_k is not None else s.rrf_k),
            include_chunks=(
                s.recall_include_chunks if include_chunks is None else bool(include_chunks)
            ),
            chunks_per_candidate=max(
                0,
                min(
                    10,
                    chunks_per_candidate
                    if chunks_per_candidate is not None
                    else s.recall_chunks_per_candidate,
                ),
            ),
        )

    # ---------- 向量 ----------
    def _job_vectors(self, job: dict[str, Any]) -> dict[str, list[float]]:
        texts = job_vector_texts(job)
        ordered = [texts[name] for name in JOB_SIDE_VECTORS]
        vectors = self.embedding.embed_texts(ordered)

        expected = self.settings.embedding_dim
        for vector in vectors:
            if len(vector) != expected:
                raise AppError(
                    ErrorCode.EMBEDDING_DIM_MISMATCH,
                    f"embedding 维度 {len(vector)} != 配置 {expected}",
                    status_code=500,
                )
        return {name: vectors[i] for i, name in enumerate(JOB_SIDE_VECTORS)}

    def _search_all(
        self, vectors: Mapping[str, list[float]], query_filter: Any, top_k: int
    ) -> dict[str, list[SearchHit]]:
        hits_by_vector: dict[str, list[SearchHit]] = {}
        for vector_name in JOB_SIDE_VECTORS:
            hits_by_vector[vector_name] = self.store.search_candidates(
                vector_name=VECTOR_PAIRING[vector_name],
                query_vector=vectors[vector_name],
                query_filter=query_filter,
                limit=top_k,
            )
        return hits_by_vector

    # ---------- 片段 ----------
    def _attach_chunks(
        self,
        candidates: list[MergedCandidate],
        *,
        summary_vector: Sequence[float],
        chunks_per_candidate: int,
    ) -> tuple[int, bool]:
        """按父文档批量取片段，一次请求搞定；返回 (挂载条数, 是否不可用)。"""
        if not candidates or chunks_per_candidate <= 0:
            return 0, False

        doc_ids = [c.candidate_id for c in candidates]
        hits = self.store.search_chunks(
            query_vector=summary_vector,
            doc_ids=doc_ids,
            limit=max(1, len(doc_ids) * chunks_per_candidate),
        )

        if not hits:
            return 0, True

        by_candidate: dict[str, list[dict[str, Any]]] = {}
        for hit in hits:
            doc_id = hit.doc_id
            chunk_id = hit.payload.get("chunk_id")
            if not doc_id or not chunk_id:
                continue
            bucket = by_candidate.setdefault(doc_id, [])
            if len(bucket) >= chunks_per_candidate:
                continue
            bucket.append(
                {
                    "chunk_id": str(chunk_id),
                    "chunk_index": int(hit.payload.get("chunk_index") or 0),
                    "score": round(float(hit.score), 6),
                    "quote": str(hit.payload.get("chunk_text") or ""),
                    "start_offset": int(hit.payload.get("start_offset") or 0),
                    "end_offset": int(hit.payload.get("end_offset") or 0),
                }
            )

        attached = 0
        for candidate in candidates:
            chunks = by_candidate.get(candidate.candidate_id) or []
            chunks.sort(key=lambda c: (-c["score"], c["chunk_index"]))
            candidate.chunks = chunks
            attached += len(chunks)
        return attached, attached == 0

    # ---------- 主流程 ----------
    def recall(self, params: RecallParams) -> dict[str, Any]:
        job = params.job
        hard_filters = job.get("hard_filters") or {}

        # 过滤只在这里构造一次，并原样传给每一路检索
        query_filter = build_candidate_filter(hard_filters)
        vectors = self._job_vectors(job)

        hits_by_vector = self._search_all(vectors, query_filter, params.top_k_per_vector)
        merged = merge_rrf(hits_by_vector, k=params.rrf_k)
        candidates_fused = len(merged)
        top = merged[: params.limit]

        chunks_attached, chunks_unavailable = (0, False)
        if params.include_chunks:
            chunks_attached, chunks_unavailable = self._attach_chunks(
                top,
                summary_vector=vectors["summary_vec"],
                chunks_per_candidate=params.chunks_per_candidate,
            )

        degraded_reason = None
        if not top:
            degraded_reason = "NO_HITS"
        elif chunks_unavailable:
            degraded_reason = "CHUNKS_UNAVAILABLE"

        logger.info(
            "召回完成：job=%s fused=%d returned=%d chunks=%d",
            params.job_id,
            candidates_fused,
            len(top),
            chunks_attached,
        )

        return {
            "schema_version": "1.0",
            "query": {
                "job_id": params.job_id,
                "job_title": (job.get("basic") or {}).get("title"),
                "vectors": list(JOB_SIDE_VECTORS),
                "top_k_per_vector": params.top_k_per_vector,
                "rrf_k": params.rrf_k,
                "limit": params.limit,
                "include_chunks": params.include_chunks,
            },
            "filter": {
                "cities": list(hard_filters.get("cities") or []),
                "min_years": hard_filters.get("min_years"),
                "degrees": list(hard_filters.get("degrees") or []),
                "must_have_skills": list(hard_filters.get("must_have_skills") or []),
                "pushed_down": True,
            },
            "candidates": [
                self._candidate_to_dict(rank, candidate)
                for rank, candidate in enumerate(top, start=1)
            ],
            "stats": {
                "candidates_fused": candidates_fused,
                "returned": len(top),
                "chunks_attached": chunks_attached,
                "per_vector_hits": {name: len(hits) for name, hits in hits_by_vector.items()},
                "degraded_reason": degraded_reason,
            },
        }

    @staticmethod
    def _candidate_to_dict(rank: int, candidate: MergedCandidate) -> dict[str, Any]:
        payload = candidate.payload or {}
        basic = payload.get("basic") or {}
        return {
            "rank": rank,
            "candidate_id": candidate.candidate_id,
            "rrf_score": candidate.rrf_score,
            "vectors_matched": candidate.vectors_matched,
            "vector_scores": dict(candidate.vector_scores),
            "vector_ranks": dict(candidate.vector_ranks),
            "payload": {
                "city": str(basic.get("city") or "未知"),
                "years_experience": float(basic.get("years_experience") or 0.0),
                "education_degrees": list(payload.get("education_degrees") or []),
                "skill_names": list(payload.get("skill_names") or []),
                "title": payload.get("title"),
                "project_ids": (
                    [str(payload["project_id"])] if payload.get("project_id") else []
                ),
            },
            "chunks": list(candidate.chunks),
        }
