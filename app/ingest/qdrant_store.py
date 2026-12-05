"""Qdrant 访问层：集合初始化、多路向量写入、硬过滤下推、多路检索（ADR-0001 §2.5，ADR-0004 §2.1）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    HnswConfigDiff,
    MatchAny,
    PointStruct,
    Range,
    VectorParams,
)

from app.clients.embedding import CONTRACT_DIM
from app.config import Settings, get_settings
from app.errors import AppError, ErrorCode
from app.ingest.vectors import (
    CANDIDATE_ALL_VECTORS,
    JOB_VECTORS,
)

logger = logging.getLogger(__name__)

# 硬过滤字段名与 ADR-0001 §2.4 / job.schema.json pushdown_targets 的 const 绑定
CITY_KEY = "basic.city"
YEARS_KEY = "basic.years_experience"
DEGREES_KEY = "education_degrees"
SKILLS_KEY = "skill_names"
DOC_ID_KEY = "doc_id"

PUSHDOWN_CONTRACT: dict[str, str] = {
    "cities": CITY_KEY,
    "min_years": YEARS_KEY,
    "degrees": DEGREES_KEY,
    "must_have_skills": SKILLS_KEY,
}


def _normalize_payload_key(value: str) -> str:
    """契约里用 `payload.basic.city` 记法，真实 Qdrant payload key 是 `basic.city`。"""
    return value[len("payload.") :] if value.startswith("payload.") else value


def assert_pushdown_contract(hard_filters: dict[str, Any]) -> None:
    """契约漂移检测：pushdown_targets 里出现非预期字段名直接报错，不允许"悄悄换个 key"。"""
    targets = hard_filters.get("pushdown_targets") or {}
    for key, expected in PUSHDOWN_CONTRACT.items():
        declared = targets.get(key)
        if declared is not None and _normalize_payload_key(declared) != expected:
            raise ValueError(
                f"pushdown_targets.{key}={declared!r} 与契约 {expected!r} 不一致（ADR-0001 §2.5）"
            )


def build_candidate_filter(hard_filters: dict[str, Any]) -> Filter:
    """把岗位硬性条件翻译成 Qdrant Filter —— 唯一的过滤入口。

    调用方必须把返回值作为 query_filter 传入检索，**禁止**召回后再用 Python 过滤。
    """
    assert_pushdown_contract(hard_filters)

    conditions: list[Any] = []

    cities = [c for c in hard_filters.get("cities") or [] if c]
    if cities:
        conditions.append(FieldCondition(key=CITY_KEY, match=MatchAny(any=cities)))

    min_years = hard_filters.get("min_years")
    if min_years is not None:
        conditions.append(FieldCondition(key=YEARS_KEY, range=Range(gte=float(min_years))))

    degrees = [d for d in hard_filters.get("degrees") or [] if d]
    if degrees:
        conditions.append(FieldCondition(key=DEGREES_KEY, match=MatchAny(any=degrees)))

    skills = [s for s in hard_filters.get("must_have_skills") or [] if s]
    if skills:
        conditions.append(FieldCondition(key=SKILLS_KEY, match=MatchAny(any=skills)))

    return Filter(must=conditions)


@dataclass(frozen=True)
class SearchHit:
    """与 qdrant-client 解耦的命中结构：召回层只依赖它，便于 mock。"""

    point_id: str
    score: float
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def doc_id(self) -> str | None:
        value = self.payload.get(DOC_ID_KEY)
        return str(value) if value else None


class QdrantStore:
    """轻量封装：集合管理 + 写入 + 计数 + 多路检索。"""

    def __init__(
        self,
        client: QdrantClient,
        *,
        collection_candidates: str,
        collection_jobs: str,
        collection_chunks: str = "chunks_v1",
        chunk_vector_name: str = "chunk_vec",
        dim: int = CONTRACT_DIM,
        hnsw_m: int = 16,
        hnsw_ef_construct: int = 200,
    ) -> None:
        self.client = client
        self.collection_candidates = collection_candidates
        self.collection_jobs = collection_jobs
        self.collection_chunks = collection_chunks
        self.chunk_vector_name = chunk_vector_name
        self.dim = dim
        self._hnsw = HnswConfigDiff(m=hnsw_m, ef_construct=hnsw_ef_construct)

    # ---------- 构造 ----------
    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "QdrantStore":
        settings = settings or get_settings()
        client = QdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            timeout=settings.qdrant_timeout_seconds,
        )
        return cls(
            client,
            collection_candidates=settings.qdrant_collection_candidates,
            collection_jobs=settings.qdrant_collection_jobs,
            collection_chunks=settings.qdrant_collection_chunks,
            chunk_vector_name=settings.chunk_vector_name,
            dim=CONTRACT_DIM,
            hnsw_m=settings.qdrant_hnsw_m,
            hnsw_ef_construct=settings.qdrant_hnsw_ef_construct,
        )

    # ---------- 集合 ----------
    def _vector_config(self, names: Iterable[str]) -> dict[str, VectorParams]:
        return {
            name: VectorParams(size=self.dim, distance=Distance.COSINE, hnsw_config=self._hnsw)
            for name in names
        }

    def _ensure_collection(self, name: str, names: Iterable[str]) -> None:
        try:
            if self.client.collection_exists(name):
                return
            self.client.create_collection(
                collection_name=name, vectors_config=self._vector_config(names)
            )
            logger.info("已创建集合 %s（%d 路命名向量）", name, len(list(names)))
        except Exception as exc:  # noqa: BLE001
            raise AppError(
                ErrorCode.QDRANT_UNAVAILABLE,
                f"无法初始化 Qdrant 集合 {name}：{exc}",
                status_code=503,
                details={"collection": name},
            ) from exc

    def ensure_collections(self) -> None:
        self._ensure_collection(self.collection_candidates, CANDIDATE_ALL_VECTORS)
        self._ensure_collection(self.collection_jobs, JOB_VECTORS)
        self._ensure_collection(self.collection_chunks, (self.chunk_vector_name,))

    def ensure_payload_indexes(self) -> None:
        """为硬过滤字段建索引；失败不阻塞写入，但要留日志。"""
        index_specs = [
            (self.collection_candidates, CITY_KEY, "keyword"),
            (self.collection_candidates, YEARS_KEY, "float"),
            (self.collection_candidates, DEGREES_KEY, "keyword"),
            (self.collection_candidates, SKILLS_KEY, "keyword"),
            (self.collection_chunks, DOC_ID_KEY, "keyword"),
        ]
        for collection, field_name, schema in index_specs:
            try:
                self.client.create_payload_index(
                    collection_name=collection, field_name=field_name, field_schema=schema
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("payload 索引 %s.%s 未创建：%s", collection, field_name, exc)

    # ---------- 写入 ----------
    def _upsert(self, collection: str, points: list[PointStruct]) -> int:
        if not points:
            return 0
        try:
            self.client.upsert(collection_name=collection, points=points, wait=True)
        except Exception as exc:  # noqa: BLE001
            raise AppError(
                ErrorCode.QDRANT_UNAVAILABLE,
                f"写入 Qdrant 失败：{exc}",
                status_code=503,
                details={"collection": collection, "points": len(points)},
            ) from exc
        return len(points)

    def upsert_candidates(self, points: list[PointStruct]) -> int:
        self._ensure_collection(self.collection_candidates, CANDIDATE_ALL_VECTORS)
        return self._upsert(self.collection_candidates, points)

    def upsert_jobs(self, points: list[PointStruct]) -> int:
        self._ensure_collection(self.collection_jobs, JOB_VECTORS)
        return self._upsert(self.collection_jobs, points)

    def upsert_chunks(self, points: list[PointStruct]) -> int:
        self._ensure_collection(self.collection_chunks, (self.chunk_vector_name,))
        return self._upsert(self.collection_chunks, points)

    # ---------- 检索 ----------
    def _search(
        self,
        collection: str,
        *,
        vector_name: str,
        query_vector: Sequence[float],
        query_filter: Filter | None,
        limit: int,
    ) -> list[SearchHit]:
        try:
            response = self.client.query_points(
                collection_name=collection,
                query=list(query_vector),
                using=vector_name,
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
            )
            points = response.points
        except AttributeError:  # 旧版 qdrant-client 无 query_points
            points = self.client.search(
                collection_name=collection,
                query_vector=(vector_name, list(query_vector)),
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise AppError(
                ErrorCode.QDRANT_UNAVAILABLE,
                f"检索集合 {collection} 失败：{exc}",
                status_code=503,
                details={"collection": collection, "vector": vector_name},
            ) from exc

        return [
            SearchHit(point_id=str(p.id), score=float(p.score), payload=dict(p.payload or {}))
            for p in points
        ]

    def search_candidates(
        self,
        *,
        vector_name: str,
        query_vector: Sequence[float],
        query_filter: Filter,
        limit: int,
    ) -> list[SearchHit]:
        """单路检索候选人集合；query_filter 必须是 build_candidate_filter() 的产物。"""
        return self._search(
            self.collection_candidates,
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
        """按父文档 ID 取回原文片段；doc_ids 为空直接返回空，不发请求。"""
        if not doc_ids:
            return []
        chunk_filter = Filter(must=[FieldCondition(key=DOC_ID_KEY, match=MatchAny(any=list(doc_ids)))])
        return self._search(
            self.collection_chunks,
            vector_name=self.chunk_vector_name,
            query_vector=query_vector,
            query_filter=chunk_filter,
            limit=limit,
        )

    # ---------- 观测 ----------
    def count(self, collection: str) -> int:
        try:
            return int(self.client.count(collection_name=collection, exact=True).count)
        except Exception as exc:  # noqa: BLE001
            raise AppError(
                ErrorCode.QDRANT_UNAVAILABLE,
                f"读取集合 {collection} 统计失败：{exc}",
                status_code=503,
                details={"collection": collection},
            ) from exc

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:  # noqa: BLE001 - 关闭失败无需影响主流程
            pass
