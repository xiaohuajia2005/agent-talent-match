"""报告服务（P4，ADR-0006 §3）：构建 → 契约校验 → 入库 → 查询。"""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings, get_settings
from app.contracts import validate_report
from app.errors import AppError, ErrorCode
from app.report.scoring import build_report
from app.report.store import ReportStore

logger = logging.getLogger(__name__)


class ReportService:
    def __init__(self, *, store: ReportStore, settings: Settings | None = None) -> None:
        self.store = store
        self.settings = settings or get_settings()

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, *, store: ReportStore | None = None
    ) -> "ReportService":
        settings = settings or get_settings()
        return cls(store=store or ReportStore.from_settings(settings), settings=settings)

    # ------------------------------------------------------------ 写
    def publish(
        self,
        *,
        thread_id: str,
        job_id: str,
        job: dict[str, Any],
        draft: dict[str, Any],
        approved_at: str | None = None,
    ) -> dict[str, Any]:
        """只有人工 approve 才会走到这里；构建完先过契约再入库。"""

        if not job or not (job.get("requirements") or []):
            raise AppError(
                ErrorCode.REPORT_BUILD_FAILED,
                "无法生成报告：岗位缺少 requirements（草稿无法绑定权重）",
                status_code=500,
                details={"thread_id": thread_id, "job_id": job_id},
            )

        report = build_report(
            thread_id=thread_id,
            job_id=job_id,
            job=job,
            draft=draft,
            approved_at=approved_at,
        )
        validate_report(report)
        self.store.save(report)
        logger.info(
            "报告已入库：report=%s thread=%s job=%s 候选=%d 最佳=%.2f",
            report["report_id"],
            thread_id,
            job_id,
            report["summary"]["candidates"],
            report["summary"]["best_score"] or 0.0,
        )
        return report

    # ------------------------------------------------------------ 读
    def get(self, report_id: str) -> dict[str, Any]:
        report = self.store.get(report_id)
        if report is None:
            raise AppError(
                ErrorCode.REPORT_NOT_FOUND,
                f"报告不存在：{report_id}",
                status_code=404,
                details={"report_id": report_id},
            )
        return report

    def list_by_job(self, job_id: str, *, limit: int | None = None) -> dict[str, Any]:
        final_limit = limit if limit is not None else self.settings.report_list_default_limit
        final_limit = max(1, min(int(final_limit), self.settings.report_list_max_limit))
        reports = self.store.list_by_job(job_id, limit=final_limit)
        return {
            "schema_version": "1.0",
            "job_id": job_id,
            "limit": final_limit,
            "count": len(reports),
            "reports": reports,
        }

    def report_id_for_thread(self, thread_id: str) -> str | None:
        report = self.store.find_by_thread(thread_id)
        return report["report_id"] if report else None

    def close(self) -> None:
        self.store.close()
