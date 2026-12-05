"""摄取编排：PDF/JD → 文本 → 切分 → 结构化 → 向量 → Qdrant（ADR-0003 §2.1，ADR-0004 §2.5）。"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any

from app.clients.embedding import EmbeddingClient
from app.clients.llm import LLMClient
from app.config import Settings, get_settings
from app.contracts import validate_job, validate_payload
from app.errors import AppError, ErrorCode
from app.ingest.chunker import Chunk, chunk_document
from app.ingest.jd_parser import parse_job
from app.ingest.pdf import load_pdf_text
from app.ingest.parser import parse_candidate
from app.ingest.qdrant_store import QdrantStore
from app.ingest.vectors import (
    CANDIDATE_PROFILE_VECTORS,
    JOB_VECTORS,
    build_candidate_points,
    build_chunk_points,
    build_job_point,
    candidate_vector_texts,
    education_degrees,
    job_canonical_text,
    job_vector_texts,
    project_vector_texts,
    skill_names,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ParsedResume:
    doc_id: str
    text: str
    chunks: list[Chunk]
    candidate: dict[str, Any]


class IngestPipeline:
    """把依赖注入进来，便于单测替换 LLM / Embedding / Qdrant。"""

    def __init__(
        self,
        *,
        llm: LLMClient,
        embedding: EmbeddingClient,
        store: QdrantStore,
        settings: Settings,
    ) -> None:
        self.llm = llm
        self.embedding = embedding
        self.store = store
        self.settings = settings

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "IngestPipeline":
        from app.clients.embedding import build_embedding_client
        from app.clients.llm import build_llm_client

        settings = settings or get_settings()
        return cls(
            llm=build_llm_client(settings),
            embedding=build_embedding_client(settings),
            store=QdrantStore.from_settings(settings),
            settings=settings,
        )

    # ---------- 简历 ----------
    def parse_resume(self, data: bytes, filename: str) -> ParsedResume:
        text = load_pdf_text(data, self.settings.min_extracted_chars)
        doc_id = "cand-" + hashlib.sha256(data).hexdigest()[:10]
        chunks = chunk_document(doc_id, text)

        candidate = parse_candidate(
            text, doc_id=doc_id, source_file=filename, llm=self.llm
        )
        logger.info(
            "简历解析完成：doc_id=%s chars=%d chunks=%d", doc_id, len(text), len(chunks)
        )
        return ParsedResume(doc_id=doc_id, text=text, chunks=chunks, candidate=candidate)

    # ---------- 向量与写入 ----------
    def _embed_checked(self, texts: list[str]) -> list[list[float]]:
        vectors = self.embedding.embed_texts(texts)
        expected = self.settings.embedding_dim
        for vec in vectors:
            if len(vec) != expected:
                raise AppError(
                    ErrorCode.EMBEDDING_DIM_MISMATCH,
                    f"embedding 维度 {len(vec)} != 配置 {expected}",
                    status_code=500,
                )
        return vectors

    def _chunk_points(
        self,
        *,
        doc_id: str,
        doc_kind: str,
        chunks: list[Chunk],
        vectors: list[list[float]],
        basic: dict[str, Any],
        degrees: list[str],
        skills: list[str],
        source_file: str,
        title: str,
    ) -> list:
        return build_chunk_points(
            doc_id=doc_id,
            doc_kind=doc_kind,
            chunks=chunks,
            vectors=vectors,
            basic=basic,
            degrees=degrees,
            skills=skills,
            chunker_version=self.settings.chunker_version,
            source_file=source_file,
            title=title,
            chunk_vector_name=self.settings.chunk_vector_name,
        )

    def ingest_resume(self, data: bytes, filename: str) -> dict[str, Any]:
        parsed = self.parse_resume(data, filename)
        candidate = parsed.candidate

        profile_texts = candidate_vector_texts(candidate)
        project_pairs = project_vector_texts(candidate)

        ordered_texts = [profile_texts[name] for name in CANDIDATE_PROFILE_VECTORS]
        ordered_texts += [text for _, text in project_pairs]
        ordered_texts += [chunk.text for chunk in parsed.chunks]
        vectors = self._embed_checked(ordered_texts)

        profile_vectors = {
            name: vectors[i] for i, name in enumerate(CANDIDATE_PROFILE_VECTORS)
        }
        offset = len(CANDIDATE_PROFILE_VECTORS)
        project_vectors = {
            project_id: vectors[offset + i] for i, (project_id, _) in enumerate(project_pairs)
        }
        chunk_vectors = vectors[offset + len(project_pairs) :]

        points = build_candidate_points(
            candidate,
            profile_vectors=profile_vectors,
            project_vectors=project_vectors,
            chunker_version=self.settings.chunker_version,
        )
        chunk_points = self._chunk_points(
            doc_id=candidate["candidate_id"],
            doc_kind="candidate",
            chunks=parsed.chunks,
            vectors=chunk_vectors,
            basic=candidate.get("basic") or {},
            degrees=education_degrees(candidate),
            skills=skill_names(candidate),
            source_file=filename,
            title=(candidate.get("basic") or {}).get("target_title") or "",
        )
        for point in points + chunk_points:
            validate_payload(dict(point.payload))

        self.store.ensure_collections()
        written = self.store.upsert_candidates(points)
        chunks_written = self.store.upsert_chunks(chunk_points)

        return {
            "candidate_id": candidate["candidate_id"],
            "collection": self.store.collection_candidates,
            "chunk_collection": self.store.collection_chunks,
            "points_indexed": written,
            "chunks_indexed": chunks_written,
            "named_vectors": list(CANDIDATE_PROFILE_VECTORS) + ["project_vec"],
            "chunks": len(parsed.chunks),
            "text_chars": len(parsed.text),
        }

    # ---------- 岗位 ----------
    def parse_job_text(self, text: str, *, job_id: str | None = None) -> dict[str, Any]:
        if not text or not text.strip():
            raise AppError(
                ErrorCode.BAD_REQUEST,
                "job_text 不能为空",
                status_code=422,
                details={"field": "job_text"},
            )
        resolved_id = job_id or "job-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
        return parse_job(
            text,
            job_id=resolved_id,
            source="jd/inline",
            llm=self.llm,
            max_input_chars=self.settings.jd_max_input_chars,
        )

    def ingest_job(self, job: dict[str, Any], *, jd_text: str | None = None) -> dict[str, Any]:
        """岗位入库：结构化 job + 4 路向量 + JD 分块（分块供 P3 证据回查）。"""
        validate_job(job)

        texts = job_vector_texts(job)
        canonical = jd_text.strip() if jd_text and jd_text.strip() else job_canonical_text(job)
        chunks = chunk_document(job["job_id"], canonical)

        ordered_texts = [texts[name] for name in JOB_VECTORS] + [c.text for c in chunks]
        vectors = self._embed_checked(ordered_texts)
        job_vectors = {name: vectors[i] for i, name in enumerate(JOB_VECTORS)}
        chunk_vectors = vectors[len(JOB_VECTORS) :]

        point = build_job_point(
            job, job_vectors, chunker_version=self.settings.chunker_version
        )
        chunk_points = self._chunk_points(
            doc_id=job["job_id"],
            doc_kind="job",
            chunks=chunks,
            vectors=chunk_vectors,
            basic={
                "city": (job.get("basic") or {}).get("city") or "未知",
                "years_experience": (job.get("hard_filters") or {}).get("min_years") or 0.0,
            },
            degrees=list((job.get("hard_filters") or {}).get("degrees") or []),
            skills=list((job.get("hard_filters") or {}).get("must_have_skills") or []),
            source_file=(job.get("meta") or {}).get("source") or "jd/inline",
            title=(job.get("basic") or {}).get("title") or "",
        )
        for item in [point] + chunk_points:
            validate_payload(dict(item.payload))

        self.store.ensure_collections()
        written = self.store.upsert_jobs([point])
        chunks_written = self.store.upsert_chunks(chunk_points)

        return {
            "job_id": job["job_id"],
            "collection": self.store.collection_jobs,
            "chunk_collection": self.store.collection_chunks,
            "points_indexed": written,
            "chunks_indexed": chunks_written,
            "named_vectors": list(JOB_VECTORS),
            "title": (job.get("basic") or {}).get("title"),
            "hard_filters": job.get("hard_filters"),
        }

    def ingest_job_text(self, text: str, *, job_id: str | None = None) -> dict[str, Any]:
        """自由文本 JD → 结构化 → 入库（P2 悬置任务 ①）。"""
        job = self.parse_job_text(text, job_id=job_id)
        result = self.ingest_job(job, jd_text=text)
        result["parsed_from_text"] = True
        return result
