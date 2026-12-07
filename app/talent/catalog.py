"""Qdrant 目录读取：候选人、岗位列表与岗位原文，只读不改索引。

前端不直连 Qdrant，统一由 API 层调用本模块，保持「前端只走 API」的既有约定。
"""

from __future__ import annotations

import logging
from typing import Any

from qdrant_client.models import FieldCondition, Filter, MatchValue

from app.config import Settings, get_settings
from app.ingest.qdrant_store import DOC_ID_KEY, QdrantStore
from app.talent.roster import profile_from_payload
from app.talent.store import TalentStore

logger = logging.getLogger(__name__)


class QdrantCatalog:
    def __init__(self, store: QdrantStore | None = None, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.store = store or QdrantStore.from_settings(self.settings)

    # ---------- 候选人 ----------
    def candidate_points(self, limit: int = 512) -> list[dict[str, Any]]:
        points, _ = self.store.client.scroll(
            collection_name=self.store.collection_candidates,
            limit=limit,
            with_payload=True,
            with_vectors=False,
        )
        seen: dict[str, dict[str, Any]] = {}
        for point in points:
            payload = dict(point.payload or {})
            doc_id = payload.get("doc_id") or str(point.id)
            seen.setdefault(doc_id, payload)
        return list(seen.values())

    def resume_text(self, candidate_id: str, limit: int = 1) -> str:
        points, _ = self.store.client.scroll(
            collection_name=self.store.collection_chunks,
            scroll_filter=Filter(
                must=[FieldCondition(key=DOC_ID_KEY, match=MatchValue(value=candidate_id))]
            ),
            limit=limit * 4,
            with_payload=True,
            with_vectors=False,
        )
        rows = sorted(
            (dict(point.payload or {}) for point in points),
            key=lambda item: int(item.get("chunk_index") or 0),
        )
        return "\n".join(str(item.get("chunk_text") or "") for item in rows[:limit])

    # ---------- 岗位 ----------
    def job_points(self, limit: int = 256) -> list[dict[str, Any]]:
        points, _ = self.store.client.scroll(
            collection_name=self.store.collection_jobs,
            limit=limit,
            with_payload=True,
            with_vectors=False,
        )
        seen: dict[str, dict[str, Any]] = {}
        for point in points:
            payload = dict(point.payload or {})
            doc_id = payload.get("doc_id") or str(point.id)
            seen.setdefault(doc_id, payload)
        return list(seen.values())

    def job_text(self, job_id: str) -> str:
        return self.resume_text(job_id, limit=64)

    def job_options(self) -> list[dict[str, Any]]:
        """岗位下拉/卡片用的精简字段。"""
        options: list[dict[str, Any]] = []
        for payload in self.job_points():
            basic = payload.get("basic") or {}
            options.append(
                {
                    "job_id": payload.get("doc_id"),
                    "title": payload.get("title") or "未命名岗位",
                    "city": basic.get("city") or "",
                    "years_experience": basic.get("years_experience"),
                    "education": "、".join(payload.get("education_degrees") or []),
                    "skills": payload.get("skill_names") or [],
                    "source_file": payload.get("source_file") or "",
                    "indexed_at": payload.get("indexed_at") or "",
                }
            )
        options.sort(key=lambda item: str(item.get("indexed_at")), reverse=True)
        return options


def sync_profiles(store: TalentStore, catalog: QdrantCatalog) -> int:
    """把 Qdrant 里已有、但本地档案表缺失的候选人补进人才库（幂等）。"""
    created = 0
    existing = {row["candidate_id"] for row in store.list_profiles()}
    for payload in catalog.candidate_points():
        candidate_id = payload.get("doc_id") or ""
        if not candidate_id or candidate_id in existing:
            continue
        try:
            text = catalog.resume_text(candidate_id, limit=1)
        except Exception:  # noqa: BLE001 - 单条原文取不到不影响建档
            logger.warning("补档时读取简历原文失败：%s", candidate_id, exc_info=True)
            text = ""
        store.upsert_profile(profile_from_payload(payload, text))
        created += 1
    return created
