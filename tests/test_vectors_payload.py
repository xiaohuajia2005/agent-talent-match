"""向量文本与 PointStruct：路数、payload 契约、幂等 ID。"""

from __future__ import annotations

import json
from pathlib import Path

from app.clients.embedding import MockEmbedding
from app.contracts import validate_payload
from app.ingest.vectors import (
    CANDIDATE_PROFILE_VECTORS,
    JOB_VECTORS,
    build_candidate_points,
    build_job_point,
    candidate_vector_texts,
    job_vector_texts,
    point_id,
    project_vector_texts,
)

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = json.loads((ROOT / "examples" / "sample_candidate.json").read_text(encoding="utf-8"))
JOB = json.loads((ROOT / "examples" / "sample_job.json").read_text(encoding="utf-8"))

EMB = MockEmbedding()


def test_candidate_profile_has_four_vectors() -> None:
    texts = candidate_vector_texts(CANDIDATE)
    assert set(texts) == set(CANDIDATE_PROFILE_VECTORS)
    assert len(texts) == 4
    for value in texts.values():
        assert value.strip()


def test_project_vectors_are_per_project() -> None:
    pairs = project_vector_texts(CANDIDATE)
    assert len(pairs) == len(CANDIDATE["projects"])
    ids = [pid for pid, _ in pairs]
    assert ids == [p["project_id"] for p in CANDIDATE["projects"]]


def test_job_has_four_named_vectors() -> None:
    texts = job_vector_texts(JOB)
    assert set(texts) == set(JOB_VECTORS) == {
        "skill_vec",
        "capability_vec",
        "responsibility_vec",
        "summary_vec",
    }


def test_candidate_points_structure_and_payload_contract() -> None:
    profile = candidate_vector_texts(CANDIDATE)
    projects = {pid: EMB.embed_texts([text])[0] for pid, text in project_vector_texts(CANDIDATE)}

    points = build_candidate_points(
        CANDIDATE,
        profile_vectors={name: EMB.embed_texts([text])[0] for name, text in profile.items()},
        project_vectors=projects,
        chunker_version="chunker-0.1.0",
        indexed_at="2026-12-05T10:00:00+08:00",
    )

    assert len(points) == 1 + len(CANDIDATE["projects"])
    assert points[0].payload["vector_kind"] == "profile"
    assert set(points[0].vector) == set(CANDIDATE_PROFILE_VECTORS)
    assert points[1].payload["vector_kind"] == "project"
    assert set(points[1].vector) == {"project_vec"}
    assert points[1].payload["project_id"] == CANDIDATE["projects"][0]["project_id"]

    for point in points:
        validate_payload(dict(point.payload))


def test_point_ids_are_deterministic() -> None:
    a = point_id("cand-0001", "profile")
    b = point_id("cand-0001", "profile")
    c = point_id("cand-0001", "project:proj-001")
    assert a == b
    assert a != c


def test_job_point_payload_contract() -> None:
    texts = job_vector_texts(JOB)
    vectors = {name: EMB.embed_texts([text])[0] for name, text in texts.items()}
    point = build_job_point(JOB, vectors, chunker_version="chunker-0.1.0")

    assert set(point.vector) == set(JOB_VECTORS)
    payload = dict(point.payload)
    assert payload["vector_kind"] == "job"
    assert payload["basic"]["city"] == JOB["basic"]["city"]
    assert payload["basic"]["years_experience"] == JOB["hard_filters"]["min_years"]
    validate_payload(payload)


def test_missing_vector_raises() -> None:
    try:
        build_job_point(JOB, {"skill_vec": [0.0] * 1024}, chunker_version="x")
    except ValueError as exc:
        assert "缺少岗位向量" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("应当抛出 ValueError")
