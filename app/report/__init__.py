"""P4 报告包：纯函数打分 + 独立 sqlite 存储。"""

from __future__ import annotations

from app.report.scoring import build_report, new_report_id, score_candidate

__all__ = ["build_report", "new_report_id", "score_candidate"]
