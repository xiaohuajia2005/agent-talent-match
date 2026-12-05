"""多路向量文本构造与 PointStruct 组装（ADR-0001 §2.1/2.2，ADR-0003 §2.3/2.4）。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from qdrant_client.models import PointStruct

from app.clients.embedding import CONTRACT_DIM
from app.ingest.chunker import Chunk

NAMESPACE = uuid.UUID("6f3d1c2a-8b4e-5d97-9a1f-2c7b0e5d4a33")

# 候选人：profile 点携带 4 路，project 点携带 1 路
CANDIDATE_PROFILE_VECTORS: tuple[str, ...] = (
    "skill_vec",
    "capability_vec",
    "experience_vec",
    "summary_vec",
)
CANDIDATE_PROJECT_VECTOR = "project_vec"
CANDIDATE_ALL_VECTORS: tuple[str, ...] = (
    "skill_vec",
    "capability_vec",
    "project_vec",
    "experience_vec",
    "summary_vec",
)

# 岗位：单点 4 路
JOB_VECTORS: tuple[str, ...] = (
    "skill_vec",
    "capability_vec",
    "responsibility_vec",
    "summary_vec",
)

EMPTY_TEXT = "（无可用内容）"


def point_id(doc_id: str, suffix: str) -> str:
    """幂等：同一 doc + suffix 永远同一 ID，重复上传不会产生重复点。"""
    return str(uuid.uuid5(NAMESPACE, f"{doc_id}:{suffix}"))


def _clean(value: Any, fallback: str = EMPTY_TEXT) -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text or fallback


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {i}" for i in items if i and str(i).strip())


def candidate_vector_texts(candidate: dict) -> dict[str, str]:
    """候选人 profile 点的 4 路文本。"""
    basic = candidate.get("basic", {})
    skills = candidate.get("skills") or []
    experiences = candidate.get("experiences") or []
    projects = candidate.get("projects") or []
    claims = candidate.get("claims") or []

    skill_lines = [
        f"{s.get('name')}（{s.get('level')}，{s.get('years', 0)} 年）" for s in skills
    ]

    capability_items: list[str] = []
    for claim in claims:
        statement = claim.get("statement")
        if statement and claim.get("status") in {"MET", "PARTIALLY_MET"}:
            capability_items.append(statement)
    for exp in experiences:
        capability_items.extend(exp.get("highlights") or [])
    for project in projects:
        capability_items.extend(project.get("highlights") or [])

    experience_lines: list[str] = []
    for exp in experiences:
        period = f"{exp.get('start')} ~ {'至今' if exp.get('is_current') else exp.get('end') or '未知'}"
        experience_lines.append(
            f"{exp.get('company')} | {exp.get('title')} | {period}\n{_clean(exp.get('description'), '')}"
        )

    degrees = "、".join(sorted({e.get("degree", "") for e in basic.get("education") or []}))
    summary = (
        f"求职目标：{_clean(basic.get('target_title'))}；"
        f"城市：{_clean(basic.get('city'))}；"
        f"工作年限：{basic.get('years_experience', 0)} 年；"
        f"学历：{degrees or '未知'}；"
        f"核心技能：{'、'.join(s.get('name', '') for s in skills) or '未知'}；"
        f"项目：{'、'.join(p.get('name', '') for p in projects) or '无'}"
    )

    return {
        "skill_vec": _clean(_bullets(skill_lines) or None),
        "capability_vec": _clean(_bullets(capability_items) or None),
        "experience_vec": _clean(_bullets(experience_lines) or None),
        "summary_vec": _clean(summary),
    }


def project_vector_texts(candidate: dict) -> list[tuple[str, str]]:
    """每个项目一条独立文本：project_vec 多值化，避免项目语义被平均。"""
    result: list[tuple[str, str]] = []
    for project in candidate.get("projects") or []:
        tech = "、".join(project.get("tech_stack") or [])
        highlights = "；".join(project.get("highlights") or [])
        text = (
            f"项目：{_clean(project.get('name'))}；角色：{_clean(project.get('role'))}；"
            f"技术栈：{tech or '未知'}；描述：{_clean(project.get('description'), '')}"
            + (f"；亮点：{highlights}" if highlights else "")
        )
        result.append((project.get("project_id") or f"proj-auto-{len(result)}", text))
    return result


def job_vector_texts(job: dict) -> dict[str, str]:
    """岗位 4 路文本。"""
    basic = job.get("basic", {})
    requirements = job.get("requirements") or []
    responsibilities = job.get("responsibilities") or []

    skills = [r.get("text") for r in requirements if r.get("category") == "SKILL"]
    capabilities = [
        r.get("text")
        for r in requirements
        if r.get("category") in {"OTHER", "EXPERIENCE", "EDUCATION", "CERTIFICATE"}
    ]
    summary = (
        f"岗位：{_clean(basic.get('title'))}；公司：{_clean(basic.get('company'))}；"
        f"城市：{_clean(basic.get('city'))}；职级：{basic.get('seniority', '未知')}；"
        f"类型：{basic.get('employment_type', '未知')}；"
        f"要求概要：{'；'.join(r.get('text', '') for r in requirements[:5])}"
    )

    return {
        "skill_vec": _clean(_bullets([s for s in skills if s]) or None),
        "capability_vec": _clean(_bullets([c for c in capabilities if c]) or None),
        "responsibility_vec": _clean(_bullets([r for r in responsibilities if r]) or None),
        "summary_vec": _clean(summary),
    }


def education_degrees(candidate: dict) -> list[str]:
    degrees = {
        edu.get("degree")
        for edu in candidate.get("basic", {}).get("education") or []
        if edu.get("degree")
    }
    return sorted(degrees)


def skill_names(candidate: dict) -> list[str]:
    return [s.get("name") for s in candidate.get("skills") or [] if s.get("name")]


def build_candidate_payload(
    candidate: dict,
    *,
    vector_kind: str,
    chunker_version: str,
    indexed_at: str,
    project_id: str | None = None,
    chunk_id: str | None = None,
    chunk_index: int | None = None,
) -> dict:
    basic = candidate.get("basic", {})
    payload = {
        "doc_id": candidate["candidate_id"],
        "doc_kind": "candidate",
        "vector_kind": vector_kind,
        "basic": {
            "city": basic.get("city") or "未知",
            "years_experience": float(basic.get("years_experience") or 0.0),
        },
        "education_degrees": education_degrees(candidate),
        "skill_names": skill_names(candidate),
        "chunk_id": chunk_id,
        "chunk_index": chunk_index,
        "project_id": project_id,
        "chunker_version": chunker_version,
        "embedding_model": "bge-m3",
        "embedding_dim": CONTRACT_DIM,
        "indexed_at": indexed_at,
        "source_file": (candidate.get("meta") or {}).get("source_file") or "unknown",
        "title": basic.get("target_title") or "",
    }
    return payload


def build_candidate_points(
    candidate: dict,
    *,
    profile_vectors: dict[str, list[float]],
    project_vectors: dict[str, list[float]],
    chunker_version: str,
    indexed_at: str | None = None,
) -> list[PointStruct]:
    """profile 点（4 路）+ 每项目一个 project 点（1 路）。"""
    indexed_at = indexed_at or datetime.now(timezone.utc).isoformat()
    doc_id = candidate["candidate_id"]

    missing = [name for name in CANDIDATE_PROFILE_VECTORS if name not in profile_vectors]
    if missing:
        raise ValueError(f"缺少 profile 向量：{missing}")

    profile = PointStruct(
        id=point_id(doc_id, "profile"),
        vector={name: profile_vectors[name] for name in CANDIDATE_PROFILE_VECTORS},
        payload=build_candidate_payload(
            candidate,
            vector_kind="profile",
            chunker_version=chunker_version,
            indexed_at=indexed_at,
        ),
    )
    points = [profile]

    for project in candidate.get("projects") or []:
        project_id = project.get("project_id") or ""
        vector = project_vectors.get(project_id)
        if vector is None:
            continue
        points.append(
            PointStruct(
                id=point_id(doc_id, f"project:{project_id}"),
                vector={CANDIDATE_PROJECT_VECTOR: vector},
                payload=build_candidate_payload(
                    candidate,
                    vector_kind="project",
                    chunker_version=chunker_version,
                    indexed_at=indexed_at,
                    project_id=project_id,
                ),
            )
        )
    return points


def build_job_point(
    job: dict, vectors: dict[str, list[float]], *, chunker_version: str, indexed_at: str | None = None
) -> PointStruct:
    indexed_at = indexed_at or datetime.now(timezone.utc).isoformat()
    basic = job.get("basic", {})
    missing = [name for name in JOB_VECTORS if name not in vectors]
    if missing:
        raise ValueError(f"缺少岗位向量：{missing}")

    payload = {
        "doc_id": job["job_id"],
        "doc_kind": "job",
        "vector_kind": "job",
        "basic": {
            "city": basic.get("city") or "未知",
            "years_experience": float(
                (job.get("hard_filters") or {}).get("min_years") or 0.0
            ),
        },
        "education_degrees": sorted(
            {
                d
                for d in (job.get("hard_filters") or {}).get("degrees") or []
                if d
            }
        ),
        "skill_names": sorted(
            {
                s
                for s in (job.get("hard_filters") or {}).get("must_have_skills") or []
                if s
            }
        ),
        "chunk_id": None,
        "chunk_index": None,
        "project_id": None,
        "chunker_version": chunker_version,
        "embedding_model": "bge-m3",
        "embedding_dim": CONTRACT_DIM,
        "indexed_at": indexed_at,
        "source_file": (job.get("meta") or {}).get("source") or "unknown",
        "title": basic.get("title") or "",
    }
    return PointStruct(
        id=point_id(job["job_id"], "job"),
        vector={name: vectors[name] for name in JOB_VECTORS},
        payload=payload,
    )


def job_canonical_text(job: dict) -> str:
    """把结构化岗位还原成可切分的 JD 文本：用于自由文本未提供时生成 job chunk（证据来源）。"""
    basic = job.get("basic") or {}
    lines = [
        f"岗位：{_clean(basic.get('title'))}",
        f"公司：{_clean(basic.get('company'))}",
        f"城市：{_clean(basic.get('city'))}",
        f"职级：{basic.get('seniority') or '未知'}；类型：{basic.get('employment_type') or '未知'}",
        "",
        "岗位要求：",
    ]
    for req in job.get("requirements") or []:
        tag = "必须" if req.get("type") == "MUST_HAVE" else "加分"
        lines.append(f"- [{tag}][{req.get('category') or 'OTHER'}] {req.get('text') or ''}".rstrip())

    responsibilities = job.get("responsibilities") or []
    if responsibilities:
        lines.append("")
        lines.append("岗位职责：")
        lines.extend(f"- {r}" for r in responsibilities if r)
    return "\n".join(lines)


def build_chunk_points(
    *,
    doc_id: str,
    doc_kind: str,
    chunks: Sequence[Chunk],
    vectors: Sequence[Sequence[float]],
    basic: dict[str, Any],
    degrees: Sequence[str],
    skills: Sequence[str],
    chunker_version: str,
    source_file: str,
    title: str,
    chunk_vector_name: str = "chunk_vec",
    indexed_at: str | None = None,
) -> list[PointStruct]:
    """把切分块写成 chunks_v1 的点：payload 保留原文与偏移，chunk_id 可直接当证据引用（ADR-0004 §2.4）。"""
    if len(chunks) != len(vectors):
        raise ValueError(f"chunks({len(chunks)}) 与 vectors({len(vectors)}) 数量不一致")

    indexed_at = indexed_at or datetime.now(timezone.utc).isoformat()
    base_payload = {
        "doc_id": doc_id,
        "doc_kind": doc_kind,
        "vector_kind": "chunk",
        "basic": {
            "city": basic.get("city") or "未知",
            "years_experience": float(basic.get("years_experience") or 0.0),
        },
        "education_degrees": list(degrees),
        "skill_names": list(skills),
        "chunker_version": chunker_version,
        "embedding_model": "bge-m3",
        "embedding_dim": CONTRACT_DIM,
        "indexed_at": indexed_at,
        "source_file": source_file or "unknown",
        "title": title or "",
    }

    points: list[PointStruct] = []
    for chunk, vector in zip(chunks, vectors):
        payload = dict(base_payload)
        payload.update(
            {
                "chunk_id": chunk.chunk_id,
                "chunk_index": chunk.index,
                "chunk_text": chunk.text,
                "start_offset": chunk.start_offset,
                "end_offset": chunk.end_offset,
                "project_id": None,
            }
        )
        points.append(
            PointStruct(
                id=point_id(doc_id, f"chunk:{chunk.index}"),
                vector={chunk_vector_name: list(vector)},
                payload=payload,
            )
        )
    return points
