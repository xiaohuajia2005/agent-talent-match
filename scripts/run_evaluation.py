#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 召回-精判评测入口（agent-talent-match）。

两种模式：
    offline（默认）：直接读黄金集里自带的 predicted_candidates，纯算指标，不触 Qdrant / LLM；
    live（--live）   ：需要 RUN_EVALUATION=1，逐条跑真实 P2 召回再把候选填进评测。

用法：
    python scripts/run_evaluation.py
    python scripts/run_evaluation.py --dataset eval/golden_set.sample.json --k 5
    python scripts/run_evaluation.py --live --out eval/reports

输出：JSON 报告（默认 eval/reports/eval_<时间戳>.json）。脚本只打印指标，不做断言 ——
黄金集样本量决定了它没有资格当 CI 门槛，回归判断交给单元测试。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.evaluation.metrics import evaluate_records  # noqa: E402


def _resolve(path_text: str) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def _load_dataset(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"[FAIL] 黄金集不存在：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    records = data.get("records")
    if not isinstance(records, list) or not records:
        raise SystemExit(f"[FAIL] 黄金集缺少非空 records 数组：{path}")
    return data


def _fill_live_predictions(records: list[dict[str, Any]], *, limit: int) -> list[str]:
    """真实召回补全 predicted_candidates；需要 RUN_EVALUATION=1。"""

    if os.getenv("RUN_EVALUATION", "").strip() not in {"1", "true", "True"}:
        raise SystemExit(
            "[FAIL] --live 需要显式开关 RUN_EVALUATION=1（默认关闭，避免误触真实 Qdrant/LLM）"
        )

    from app.config import get_settings  # noqa: PLC0415
    from app.match.recall import RecallService  # noqa: PLC0415

    service = RecallService.from_settings(get_settings())
    filled: list[str] = []
    for index, record in enumerate(records, start=1):
        job = record.get("job")
        if not isinstance(job, dict):
            filled.append(f"record#{index} 缺少 job 对象，已跳过 live 召回")
            continue
        params = service.build_params(
            job=job, job_text=None, job_id=record.get("job_id"), limit=limit
        )
        result = service.recall(params)
        record["predicted_candidates"] = [
            item.get("candidate_id")
            for item in result.get("candidates") or []
            if isinstance(item, dict)
        ]
        filled.append(f"record#{index} 召回 {len(record['predicted_candidates'])} 个候选")
    return filled


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="召回-精判评测（P4）")
    parser.add_argument("--dataset", default=os.getenv("EVALUATION_DATASET_PATH", "eval/golden_set.sample.json"))
    parser.add_argument("--out", default=os.getenv("EVALUATION_REPORT_DIR", "eval/reports"))
    parser.add_argument("--k", type=int, default=int(os.getenv("EVALUATION_K", "10")))
    parser.add_argument("--live", action="store_true", help="跑真实召回（需要 RUN_EVALUATION=1）")
    parser.add_argument("--limit", type=int, default=20, help="live 模式每条 query 的召回上限")
    args = parser.parse_args()

    dataset_path = _resolve(args.dataset)
    out_dir = _resolve(args.out)
    dataset = _load_dataset(dataset_path)
    records = list(dataset["records"])
    k = max(1, int(args.k))

    notes: list[str] = []
    mode = "offline"
    if args.live:
        mode = "live"
        notes.extend(_fill_live_predictions(records, limit=max(1, int(args.limit))))
    else:
        missing = [
            str(record.get("query_id") or record.get("job_id") or index)
            for index, record in enumerate(records, start=1)
            if "predicted_candidates" not in record
        ]
        if missing:
            raise SystemExit(
                "[FAIL] offline 模式下这些 query 缺少 predicted_candidates，"
                f"请补齐或改用 --live：{', '.join(missing)}"
            )

    metrics = evaluate_records(records, k=k)
    metrics["schema_version"] = "1.0"

    now = datetime.now(timezone.utc)
    payload = {
        "schema_version": "1.0",
        "generated_at": now.isoformat(),
        "dataset": str(dataset_path),
        "mode": mode,
        "k": k,
        "notes": notes,
        "metrics": metrics,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"eval_{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    macro = metrics["macro"]
    micro = metrics["micro"]
    print("=" * 68)
    print(f"数据集 : {dataset_path}（{metrics['queries']} 条 query，k={k}，模式={mode}）")
    print(f"macro  : Recall@{k}={macro['recall']:.4f}  Precision@{k}={macro['precision']:.4f}  F1={macro['f1']:.4f}")
    print(f"micro  : TP={micro['tp']} FP={micro['fp']} FN={micro['fn']}  "
          f"Recall={micro['recall']:.4f}  Precision={micro['precision']:.4f}  F1={micro['f1']:.4f}")
    for row in metrics["per_query"]:
        print(f"  - {row['query_id']:<16} R={row['recall']:.4f} P={row['precision']:.4f} F1={row['f1']:.4f}")
    for note in notes:
        print(f"  [note] {note}")
    print(f"报告已写入：{out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
