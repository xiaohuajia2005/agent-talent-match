"""MatchReport 持久化（P4，ADR-0006 §3）。

独立的 `match_reports` 表 + 独立 sqlite 文件（默认 data/app.sqlite），
与 LangGraph 的 data/checkpoints.sqlite 完全解耦：checkpoint 可丢，报告不可丢。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS match_reports (
    report_id       TEXT PRIMARY KEY,
    job_id          TEXT NOT NULL,
    thread_id       TEXT NOT NULL UNIQUE,
    total_score     REAL NOT NULL,
    recommendation  TEXT NOT NULL,
    approval_status TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    approved_at     TEXT NOT NULL,
    payload         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_match_reports_job
    ON match_reports(job_id, approved_at DESC);
"""


def resolve_db_path(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    raw = settings.report_db_path or settings.sqlite_path
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


class ReportStore:
    """极简仓储：写入幂等（report_id / thread_id 唯一），读取按契约原样返回。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()
        logger.info("MatchReport 业务库就绪：%s", self.path)

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "ReportStore":
        return cls(resolve_db_path(settings))

    def save(self, report: dict[str, Any]) -> None:
        payload = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        summary = report.get("summary") or {}
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO match_reports
                    (report_id, job_id, thread_id, total_score, recommendation,
                     approval_status, created_at, approved_at, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_id) DO UPDATE SET
                    total_score=excluded.total_score,
                    recommendation=excluded.recommendation,
                    approval_status=excluded.approval_status,
                    approved_at=excluded.approved_at,
                    payload=excluded.payload
                """,
                (
                    report["report_id"],
                    report["job_id"],
                    report["thread_id"],
                    float(summary.get("best_score") or 0.0),
                    str(summary.get("recommendation") or "INSUFFICIENT_EVIDENCE"),
                    report["approval_status"],
                    report["created_at"],
                    report["approved_at"],
                    payload,
                ),
            )
            self._conn.commit()

    def get(self, report_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT payload FROM match_reports WHERE report_id = ?", (report_id,)
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_by_job(self, job_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT payload FROM match_reports
             WHERE job_id = ?
             ORDER BY approved_at DESC, report_id ASC
             LIMIT ?
            """,
            (job_id, int(limit)),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def find_by_thread(self, thread_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT payload FROM match_reports WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def count_by_job(self, job_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(1) AS n FROM match_reports WHERE job_id = ?", (job_id,)
        ).fetchone()
        return int(row["n"]) if row else 0

    def list_all(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        """按审批时间倒序取最近 N 份正式报告（供离线指标汇总用）。"""

        rows = self._conn.execute(
            """
            SELECT payload FROM match_reports
             ORDER BY approved_at DESC, report_id ASC
             LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响进程退出
                logger.warning("关闭报告库连接失败", exc_info=True)
