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

REQUIRED_PROVENANCE = (
    "run_id",
    "backend",
    "qdrant_endpoint",
    "golden_set",
    "golden_set_path",
    "golden_count",
    "zero_guard",
)


def _newest_eval_report(directory: Path) -> Path | None:
    files = sorted(directory.glob("eval_*.json"))
    return files[-1] if files else None


def _load_eval_provenance(out_dir: Path, explicit: str | None) -> tuple[dict, list[str]]:
    """读取最新一份 eval 报告的溯源块；缺失就告警，绝不静默汇总。

    live_metrics 汇总的是业务库里的正式报告，而"这批报告是在什么环境下评出来的"只有
    eval 报告的 provenance 能说清。缺字段或 backend 不是 live 时，只告警、不阻断，
    因为业务指标本身仍然有效，但必须让人看见"这份数字没有被核对过"。
    """

    path = Path(explicit) if explicit else _newest_eval_report(out_dir)
    if path is None:
        return {}, [f"{out_dir} 下没有 eval_*.json，无法核对评测溯源（先跑 scripts/run_evaluation.py）"]
    if not path.exists():
        return {}, [f"指定的 eval 报告不存在：{path}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"path": str(path)}, [f"eval 报告无法解析（{exc}）：{path}"]

    provenance = data.get("provenance")
    warnings: list[str] = []
    if not isinstance(provenance, dict):
        return {"path": str(path)}, [f"eval 报告缺少 provenance 块（应为 {', '.join(REQUIRED_PROVENANCE)}）：{path}"]

    missing = [key for key in REQUIRED_PROVENANCE if key not in provenance]
    if missing:
        warnings.append(f"eval 报告 provenance 缺字段：{', '.join(missing)}（{path.name}）")
    backend = provenance.get("backend")
    if backend and backend != "live":
        warnings.append(f"eval 报告 backend={backend}，不是 live，不能当作真实链路指标（{path.name}）")
    if provenance.get("zero_guard") is True:
        warnings.append(f"eval 报告触发全零守卫（zero_guard=true），指标不可信（{path.name}）")

    enriched = dict(provenance)
    enriched["path"] = str(path)
    return enriched, warnings



def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="汇总 MatchReport 指标")
    parser.add_argument("--db", default=None, help="报告库路径（默认取 REPORT_DB_PATH / SQLITE_PATH）")
    parser.add_argument("--job-id", action="append", default=None, help="只看指定岗位，可重复")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--out", default=None, help="输出 json 路径")
    parser.add_argument("--eval-report", default=None, help="用于核对溯源的 eval 报告（默认取最新一份）")
    parser.add_argument("--eval-dir", default=None, help="eval 报告目录（默认 EVALUATION_REPORT_DIR）")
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

    eval_dir = Path(args.eval_dir) if args.eval_dir else Path(settings.evaluation_report_dir)
    provenance, provenance_warnings = _load_eval_provenance(eval_dir, args.eval_report)
    summary["provenance"] = provenance
    summary["provenance_warnings"] = provenance_warnings
    for warning in provenance_warnings:
        print(f"[WARN] {warning}")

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
    if provenance:
        golden = provenance.get("golden_set") or {}
        golden_text = f"{golden.get('records', '?')} 条记录" if isinstance(golden, dict) else "?"
        print(
            "溯源：run_id={0} backend={1} zero_guard={2} golden_set={3}".format(
                provenance.get("run_id", "?"),
                provenance.get("backend", "?"),
                provenance.get("zero_guard", "?"),
                golden_text,
            )
        )
    if provenance_warnings:
        print(f"[WARN] 溯源核对有 {len(provenance_warnings)} 条告警，指标请谨慎引用")
    return 0


if __name__ == "__main__":
    sys.exit(main())
