"""P6.6 人才库单测：本地档案/原件/备注存储 + 列表装配口径 + 只读接口。

原则：不打网络、不碰真实 Qdrant，报告库与人才库都落到 tmp_path。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.main import app
from app.report.service import ReportService
from app.report.store import ReportStore
from app.talent.roster import (
    build_rows,
    derive_employment_type,
    group_by_initial,
    initial_of,
    latest_scores,
    parse_gender,
    profile_from_payload,
)
from app.talent.store import TalentStore


# ---------- 存储层 ----------
def test_store_roundtrip_profile_resume_note(tmp_path: Path) -> None:
    store = TalentStore(tmp_path / "talent.sqlite")
    store.upsert_profile(
        {
            "candidate_id": "cand-aaaaaaaa",
            "name": "张伟",
            "gender": "男",
            "employment_type": "社招",
            "target_title": "高级后端工程师",
            "city": "杭州",
            "years_experience": 6.0,
            "education": "BACHELOR",
            "skills": ["Python", "Qdrant"],
            "source_file": "resume-cn-strong.pdf",
        }
    )
    profile = store.get_profile("cand-aaaaaaaa")
    assert profile is not None
    assert profile["name"] == "张伟" and profile["skills"] == ["Python", "Qdrant"]

    # upsert 幂等且可覆盖
    store.upsert_profile({"candidate_id": "cand-aaaaaaaa", "name": "张伟（改）", "skills": []})
    assert store.get_profile("cand-aaaaaaaa")["name"] == "张伟（改）"

    saved = store.save_resume("cand-aaaaaaaa", b"%PDF-1.4 demo", filename="a.pdf")
    assert saved["size_bytes"] == len(b"%PDF-1.4 demo")
    assert store.get_resume("cand-aaaaaaaa")["content"].startswith(b"%PDF")
    assert store.resume_meta("cand-aaaaaaaa")["filename"] == "a.pdf"
    assert "content" not in store.resume_meta("cand-aaaaaaaa")

    store.set_note("cand-aaaaaaaa", "初筛通过")
    assert store.get_note("cand-aaaaaaaa")["note"] == "初筛通过"
    store.set_note("cand-aaaaaaaa", "约一面")
    assert store.notes()["cand-aaaaaaaa"]["note"] == "约一面"


# ---------- 口径 ----------
def test_initial_of_handles_chinese_and_ascii() -> None:
    assert initial_of("张伟") == "Z"
    assert initial_of("李娜") == "L"
    assert initial_of("alice") == "A"
    assert initial_of("") == "#"
    assert initial_of("1234") == "1"


def test_employment_type_and_gender_are_derived_not_invented() -> None:
    assert derive_employment_type(6.0, "6 年后端经验") == "社招"
    assert derive_employment_type(0.0, "2026 届应届生") == "校招"
    assert derive_employment_type(None, "") == ""
    assert parse_gender("姓名：张三\n性别：男") == "男"
    assert parse_gender("姓名：张三") == ""


def test_profile_from_payload_falls_back_to_resume_first_line() -> None:
    payload = {
        "doc_id": "cand-bbbbbbbb",
        "title": "后端工程师",
        "basic": {"city": "上海", "years_experience": 3.0},
        "education_degrees": ["BACHELOR"],
        "skill_names": ["Python"],
        "source_file": "resume.pdf",
    }
    profile = profile_from_payload(payload, "李娜\n后端工程师 | 上海\n性别：女")
    assert profile["candidate_id"] == "cand-bbbbbbbb"
    assert profile["name"] == "李娜"
    assert profile["gender"] == "女"
    assert profile["employment_type"] == "社招"


def test_latest_scores_keeps_newest_report_per_candidate() -> None:
    reports = [
        {
            "report_id": "rep-old",
            "job_id": "job-1",
            "created_at": "2026-01-01T00:00:00+00:00",
            "candidates": [{"candidate_id": "cand-1", "total_score": 60.0, "stats": {"coverage": 0.4}}],
        },
        {
            "report_id": "rep-new",
            "job_id": "job-2",
            "created_at": "2026-02-01T00:00:00+00:00",
            "candidates": [{"candidate_id": "cand-1", "total_score": 90.0, "stats": {"coverage": 0.8}}],
        },
    ]
    scores = latest_scores(reports)
    assert scores["cand-1"]["report_id"] == "rep-new"
    assert scores["cand-1"]["total_score"] == 90.0
    assert scores["cand-1"]["coverage"] == 0.8


def test_build_rows_sorts_by_initial_and_fills_dash_placeholders() -> None:
    profiles = [
        {"candidate_id": "cand-1", "name": "张伟", "employment_type": "社招", "gender": "男"},
        {"candidate_id": "cand-2", "name": "李娜", "employment_type": "", "gender": ""},
    ]
    scores = {"cand-1": {"job_id": "job-1", "total_score": 96.0, "coverage": 1.0, "report_id": "rep-1"}}
    rows = build_rows(profiles, scores, {"job-1": "高级后端工程师"}, {"cand-2": {"note": "待约"}})
    assert [row["name"] for row in rows] == ["李娜", "张伟"]  # L < Z
    assert rows[0]["employment_type"] == "—" and rows[0]["gender"] == "—"
    assert rows[0]["note"] == "待约"
    assert rows[1]["job_title"] == "高级后端工程师" and rows[1]["match_pct"] == 100.0
    assert [key for key, _items in group_by_initial(rows)] == ["L", "Z"]


# ---------- 接口层 ----------
class FakeCatalog:
    """只实现接口用到的方法，避免任何真实向量库访问。"""

    def candidate_points(self):
        return [
            {
                "doc_id": "cand-cccccccc",
                "title": "后端工程师",
                "basic": {"city": "杭州", "years_experience": 5.0},
                "education_degrees": ["BACHELOR"],
                "skill_names": ["Python"],
                "source_file": "resume.pdf",
            }
        ]

    def resume_text(self, candidate_id: str, limit: int = 1) -> str:
        return "王强\n后端工程师 | 杭州"

    def job_options(self):
        return [{"job_id": "job-1111", "title": "后端工程师", "city": "杭州", "skills": ["Python"]}]

    def job_text(self, job_id: str) -> str:
        return "岗位：后端工程师\n要求：3 年以上 Python 经验"


@pytest.fixture()
def talent_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, admin_headers: dict[str, str]
) -> TestClient:
    store = TalentStore(tmp_path / "talent.sqlite")
    report_service = ReportService(store=ReportStore(tmp_path / "talent.sqlite"))
    report_service.store.save(
        {
            "schema_version": "0.1.0",
            "report_id": "rep-11112222",
            "job_id": "job-1111",
            "thread_id": "th-1",
            "approval_status": "APPROVED",
            "created_at": "2026-12-07T00:00:00+00:00",
            "approved_at": "2026-12-07T00:00:00+00:00",
            "total_score": 88.0,
            "recommendation": "MATCH",
            "job_snapshot": {"job_id": "job-1111"},
            "summary": {"best_score": 88.0, "recommendation": "MATCH", "text": "整体匹配"},
            "candidates": [
                {
                    "candidate_id": "cand-cccccccc",
                    "rank": 1,
                    "total_score": 88.0,
                    "recommendation": "MATCH",
                    "needs_manual_check": False,
                    "risk_flags": [],
                    "stats": {"scored": 4, "requirements": 5, "coverage": 0.8},
                    "requirement_scores": [],
                }
            ],
        }
    )
    routes.get_talent_store.cache_clear()
    monkeypatch.setattr(routes, "get_talent_store", lambda: store)
    monkeypatch.setattr(routes, "get_catalog", lambda: FakeCatalog())
    monkeypatch.setattr(routes, "get_report_service", lambda: report_service)
    return TestClient(app, headers=admin_headers)


def test_talent_list_returns_six_columns_source_fields(talent_client: TestClient) -> None:
    payload = talent_client.get("/talent").json()
    assert payload["count"] == 1
    row = payload["candidates"][0]
    for key in ("name", "job_title", "employment_type", "gender", "llm_score", "match_pct", "initial"):
        assert key in row
    assert row["name"] == "王强"  # 从简历首行补档
    assert row["job_title"] == "后端工程师"
    assert row["llm_score"] == 88.0 and row["match_pct"] == 80.0


def test_talent_detail_note_and_resume_flow(talent_client: TestClient) -> None:
    cid = "cand-cccccccc"
    detail = talent_client.get(f"/talent/{cid}").json()
    assert detail["candidate"]["name"] == "王强"
    assert detail["report_detail"]["report_id"] == "rep-11112222"
    assert detail["resume"] is None

    assert talent_client.get(f"/talent/{cid}/resume").status_code == 404

    files = {"file": ("resume.pdf", b"%PDF-1.4 demo", "application/pdf")}
    assert talent_client.post(f"/talent/{cid}/resume", files=files).status_code == 200
    resumed = talent_client.get(f"/talent/{cid}/resume")
    assert resumed.status_code == 200
    assert resumed.content.startswith(b"%PDF")
    assert resumed.headers["content-type"].startswith("application/pdf")

    saved = talent_client.put(f"/talent/{cid}/note", json={"note": "一面通过"}).json()
    assert saved["note"] == "一面通过"
    assert talent_client.get(f"/talent/{cid}").json()["note"]["note"] == "一面通过"


def test_talent_detail_404_and_job_detail(talent_client: TestClient) -> None:
    assert talent_client.get("/talent/cand-ffffffff").status_code == 404
    job = talent_client.get("/jobs/job-1111").json()["job"]
    assert job["title"] == "后端工程师" and "Python" in job["text"]
