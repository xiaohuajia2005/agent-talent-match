#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把业务库里的正式 MatchReport 汇总成 live 链路的验收指标。

输出：控制台摘要 + eval/reports/live_metrics_<UTC时间>.json
指标：分数分布、精判降级率（UNKNOWN 占比）、证据命中率、needs_manual_check 比例、
      以及逐候选人明细（可回查 report_id / candidate_id）。

用法：
    python scripts/live_metrics.py
    python scripts/live_metrics.py --job-id job-xxxx --out eval/reports/live_metrics.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.evaluation.report_metrics import summarize_reports  # noqa: E402
from app.report.store import ReportStore, resolve_db_path  # noqa: E402


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="汇总 MatchReport 指标")
    parser.add_argument("--db", default=None, help="报告库路径（默认取 REPORT_DB_PATH / SQLITE_PATH）")
    parser.add_argument("--job-id", action="append", default=None, help="只看指定岗位，可重复")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--out", default=None, help="输出 json 路径")
    args = parser.parse_args()

    settings = get_settings()
    db_path = Path(args.db) if args.db else resolve_db_path(settings)
    if not db_path.exists():
        print(f"[FAIL] 报告库不存在：{db_path}")
        return 1

    store = ReportStore(db_path)
    if args.job_id:
        reports: list[dict] = []
        for job_id in args.job_id:
            reports.extend(store.list_by_job(job_id, limit=args.limit))
    else:
        reports = store.list_all(limit=args.limit)
    store.close()

    if not reports:
        print(f"[WARN] {db_path} 中没有正式报告（approve 后才会写入）")
        return 2

    summary = summarize_reports(reports)
    summary["source_db"] = str(db_path)
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()

    out_path = Path(args.out) if args.out else Path(settings.evaluation_report_dir) / (
        f"live_metrics_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"报告数={summary['reports']} 候选数={summary['candidates']}")
    print(f"分数：avg={summary['score']['avg']} min={summary['score']['min']} max={summary['score']['max']}")
    print(f"档位：{summary['band_counts']}")
    print(f"recommendation：{summary['recommendation_counts']}")
    print(
        "精判降级率(UNKNOWN)="
        f"{summary['unknown_ratio']}  缺证据条目占比={summary['degraded_ratio']}  "
        f"证据命中率={summary['evidence_hit_rate']}  人工复核比例={summary['needs_manual_check_ratio']}"
    )
    for row in summary["candidates_detail"]:
        print(
            f"  - {row['candidate_id']} {row['total_score']:>6} {row['recommendation']:<22} "
            f"coverage={row['coverage']} unknown={row['unknown']}/{row['requirements']} "
            f"evidences={row['verified_evidences']}/{row['evidences']} "
            f"manual={row['needs_manual_check']} report={row['report_id']}"
        )
    print(f"结果已写入 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
