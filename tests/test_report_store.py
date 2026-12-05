"""P4 报告仓储单测：独立 sqlite、幂等写入、按岗位倒序、按 thread 反查。"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.report.scoring import build_report
from app.report.store import ReportStore, resolve_db_path
from tests.utils.agent_fixtures import build_job, evidence


def _verified() -> dict:
    item = evidence()
    item.update({"verified": True, "verifier": "exact-match-v1", "verified_at": "2026-12-05T00:00:00+00:00"})
    return item


def _report(thread_id: str, job: dict, approved_at: str) -> dict:
    cand = {
        "candidate_id": "cand-0001",
        "requirement_verdicts": [
            {"requirement_id": "req-001", "verdict": "MET", "rationale": "", "evidences": [_verified()]},
            {"requirement_id": "req-002", "verdict": "UNKNOWN", "rationale": "", "evidences": []},
        ],
    }
    return build_report(
        thread_id=thread_id, job_id=job["job_id"], job=job, draft={"candidates": [cand]}, approved_at=approved_at
    )


def test_save_and_get_roundtrip(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "app.sqlite")
    report = _report("thread-0001abcdef", build_job(), "2026-12-05T00:00:00+00:00")

    store.save(report)

    assert store.get(report["report_id"]) == report
    assert store.get("rep-doesnotexist") is None
    store.close()


def test_save_is_idempotent_on_report_id(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "app.sqlite")
    report = _report("thread-0001abcdef", build_job(), "2026-12-05T00:00:00+00:00")

    store.save(report)
    store.save(report)

    assert store.count_by_job("job-test0001") == 1
    store.close()


def test_list_by_job_orders_by_approved_at_desc(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "app.sqlite")
    job = build_job()
    older = _report("thread-older00001", job, "2026-12-01T00:00:00+00:00")
    newer = _report("thread-newer00001", job, "2026-12-05T00:00:00+00:00")

    store.save(older)
    store.save(newer)

    reports = store.list_by_job("job-test0001", limit=10)
    assert [r["report_id"] for r in reports] == [newer["report_id"], older["report_id"]]
    assert store.list_by_job("job-test0001", limit=1) == [newer]
    assert store.list_by_job("job-other", limit=10) == []
    store.close()


def test_find_by_thread_and_unknown(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "app.sqlite")
    report = _report("thread-0001abcdef", build_job(), "2026-12-05T00:00:00+00:00")
    store.save(report)

    assert store.find_by_thread("thread-0001abcdef")["report_id"] == report["report_id"]
    assert store.find_by_thread("thread-nope0001") is None
    store.close()


def test_store_creates_parent_dirs(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "deeper" / "app.sqlite"
    store = ReportStore(target)

    assert target.exists()
    store.close()


def test_resolve_db_path_falls_back_to_sqlite_path(tmp_path: Path) -> None:
    settings = Settings(sqlite_path=str(tmp_path / "base.sqlite"), report_db_path="")

    assert resolve_db_path(settings) == tmp_path / "base.sqlite"


def test_resolve_db_path_prefers_report_db_path(tmp_path: Path) -> None:
    settings = Settings(
        sqlite_path=str(tmp_path / "base.sqlite"),
        report_db_path=str(tmp_path / "reports.sqlite"),
    )

    assert resolve_db_path(settings) == tmp_path / "reports.sqlite"
