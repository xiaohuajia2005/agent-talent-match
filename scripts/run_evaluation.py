#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 召回-精判评测入口（agent-talent-match）。

两种模式：
    offline（默认）：直接读黄金集里自带的 predicted_candidates，纯算指标，不触 Qdrant / LLM；
    live（--live）   ：需要 RUN_EVALUATION=1，逐条跑真实 P2 召回再把候选填进评测。

    **live 是测量工具，不是演示脚本**：进入评测循环前先做前置健康检查（Qdrant 连通性 +
    embedding 端点连通性），任一不可达即打印诊断并以非 0 退出，不写任何 eval/reports 产物。
    评测结束时若 live 指标全为 0（且一条候选都没召回），同样视为异常（全零守卫），非 0 退出。

用法：
    python scripts/run_evaluation.py
    python scripts/run_evaluation.py --dataset eval/golden_set.sample.json --k 5
    python scripts/run_evaluation.py --live --out eval/reports

输出：JSON 报告（默认 eval/reports/eval_<时间戳>.json），含 `provenance` 运行溯源字段
（run_id / backend / qdrant_endpoint / golden_set_path / golden_count / zero_guard），供 live_metrics 与人工复核对齐。

退出码：
    0  正常完成（含 offline）
    2  live 前置检查失败（Qdrant / embedding 不可达），未写产物
    3  live 指标全零且无召回（疑似环境假绿），产物已写但标记 zero_guard=true

脚本只打印指标，不做断言 —— 黄金集样本量决定了它没有资格当 CI 门槛，回归判断交给单元测试。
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

EXIT_OK = 0
EXIT_PREFLIGHT = 2
EXIT_ZERO_GUARD = 3


class PreflightError(RuntimeError):
    """live 前置检查失败：环境不可用，属于工具故障而非模型效果。"""

    def __init__(self, problems: list[str], diagnostics: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems
        self.diagnostics = diagnostics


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


# ---------------------------------------------------------------- 前置健康检查

def _preflight_timeout() -> float:
    try:
        return float(os.getenv("EVAL_PREFLIGHT_TIMEOUT", "10"))
    except ValueError:
        return 10.0


def _probe_qdrant(url: str, timeout: float | None = None) -> tuple[bool, str]:
    """探测 Qdrant REST 是否可达（GET /collections）。"""

    import httpx  # noqa: PLC0415

    endpoint = f"{(url or '').rstrip('/')}/collections"
    try:
        response = httpx.get(endpoint, timeout=timeout or _preflight_timeout())
    except Exception as exc:  # noqa: BLE001 - 连接类异常统一归类
        return False, f"{endpoint} 连接失败（{type(exc).__name__}: {exc}）"
    if response.status_code >= 400:
        return False, f"{endpoint} 返回 HTTP {response.status_code}"
    try:
        names = [c.get("name") for c in (response.json().get("result", {}).get("collections") or [])]
    except Exception:  # noqa: BLE001 - 返回体不合预期不影响"可连通"结论
        return True, f"{endpoint} 可达（返回体未解析）"
    return True, f"{endpoint} 可达，现有 collection {len(names)} 个：{', '.join(n for n in names if n) or '（空）'}"


def _probe_embedding(base_url: str, model: str, timeout: float | None = None) -> tuple[bool, str]:
    """探测 embedding 端点（OpenAI 兼容 /embeddings）是否可用。"""

    import httpx  # noqa: PLC0415

    if not base_url:
        return False, "EMBEDDING_BASE_URL 未配置（空字符串）"
    endpoint = f"{base_url.rstrip('/')}/embeddings"
    try:
        response = httpx.post(
            endpoint,
            json={"model": model or "bge-m3", "input": "preflight"},
            timeout=timeout or _preflight_timeout(),
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"{endpoint} 连接失败（{type(exc).__name__}: {exc}）"
    if response.status_code >= 400:
        return False, f"{endpoint} 返回 HTTP {response.status_code}"
    try:
        vectors = (response.json().get("data") or [])
    except Exception:  # noqa: BLE001
        return True, f"{endpoint} 可达（返回体未解析）"
    if not vectors:
        return False, f"{endpoint} 返回 200 但没有向量（返回体缺 data）"
    return True, f"{endpoint} 可达（model={model or 'bge-m3'}）"


def _preflight_live(settings: Any) -> dict[str, Any]:
    """两个依赖都要通：任一不通即抛 PreflightError，附带"缺什么、怎么起"。"""

    qdrant_url = getattr(settings, "qdrant_url", "") or ""
    embedding_url = getattr(settings, "embedding_base_url", "") or ""
    embedding_model = getattr(settings, "embedding_model", "") or ""

    qdrant_ok, qdrant_msg = _probe_qdrant(qdrant_url)
    embedding_ok, embedding_msg = _probe_embedding(embedding_url, embedding_model)

    problems: list[str] = []
    diagnostics: list[str] = []
    if not qdrant_ok:
        problems.append(f"Qdrant 不可达：{qdrant_msg}")
        diagnostics.extend([
            "启动向量库：docker compose up -d（期望 6333 监听）",
            "没有 docker 时：让 Qdrant 独立进程监听 6333，并确认 QDRANT_URL 指向它",
            "首次启动后建库：python scripts/init_qdrant.py",
        ])
    if not embedding_ok:
        problems.append(f"Embedding 端点不可用：{embedding_msg}")
        diagnostics.extend([
            "启动本地推理：ollama serve（默认 11434）",
            "拉取模型：ollama pull bge-m3",
            "确认 .env 的 EMBEDDING_BASE_URL 指向 OpenAI 兼容端点（形如 http://127.0.0.1:11434/v1）",
        ])

    if problems:
        raise PreflightError(problems, diagnostics)

    return {
        "qdrant_endpoint": qdrant_url,
        "qdrant_detail": qdrant_msg,
        "embedding_endpoint": embedding_url,
        "embedding_model": embedding_model or "bge-m3",
    }


# ---------------------------------------------------------------- 数据准备

def _fill_live_predictions(
    records: list[dict[str, Any]], *, limit: int, settings: Any = None
) -> tuple[list[str], dict[str, Any]]:
    """真实召回补全 predicted_candidates；需要 RUN_EVALUATION=1 且依赖可用。"""

    if os.getenv("RUN_EVALUATION", "").strip() not in {"1", "true", "True"}:
        raise SystemExit(
            "[FAIL] --live 需要显式开关 RUN_EVALUATION=1（默认关闭，避免误触真实 Qdrant/LLM）"
        )

    from app.config import get_settings  # noqa: PLC0415
    from app.match.recall import RecallService  # noqa: PLC0415

    settings = settings or get_settings()
    backend = _preflight_live(settings)
    print(f"[preflight] Qdrant：{backend['qdrant_detail']}")
    print(f"[preflight] Embedding：{backend['embedding_endpoint']}（model={backend['embedding_model']}）")

    service = RecallService.from_settings(settings)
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
    return filled, backend


# ---------------------------------------------------------------- 主流程

def _is_all_zero(metrics: dict[str, Any]) -> bool:
    """live 指标全零即视为异常：测量工具返回"零"和"环境假绿"必须能区分开。"""

    macro = metrics.get("macro") or {}
    return not any(float(macro.get(key) or 0.0) > 0 for key in ("recall", "precision", "f1"))


def main(argv: list[str] | None = None) -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="召回-精判评测（P4）")
    parser.add_argument("--dataset", default=os.getenv("EVALUATION_DATASET_PATH", "eval/golden_set.sample.json"))
    parser.add_argument("--out", default=os.getenv("EVALUATION_REPORT_DIR", "eval/reports"))
    parser.add_argument("--k", type=int, default=int(os.getenv("EVALUATION_K", "10")))
    parser.add_argument(
        "--offline",
        action="store_true",
        help="显式离线复算（默认行为，与 --live 互斥）：只读黄金集里自带的 predicted_candidates",
    )
    parser.add_argument("--live", action="store_true", help="跑真实召回（需要 RUN_EVALUATION=1）")
    parser.add_argument("--limit", type=int, default=20, help="live 模式每条 query 的召回上限")
    args = parser.parse_args(argv)

    dataset_path = _resolve(args.dataset)
    out_dir = _resolve(args.out)
    dataset = _load_dataset(dataset_path)
    records = list(dataset["records"])
    k = max(1, int(args.k))

    if args.live and args.offline:
        parser.error("--live 与 --offline 互斥：离线复算不要带 --live")

    notes: list[str] = []
    mode = "offline"
    backend: dict[str, Any] = {}
    if args.live:
        mode = "live"
        try:
            notes, backend = _fill_live_predictions(
                records, limit=max(1, int(args.limit))
            )
        except PreflightError as exc:
            print("[FAIL] live 前置检查未通过，本次评测不写任何产物。", file=sys.stderr)
            for problem in exc.problems:
                print(f"  - {problem}", file=sys.stderr)
            print("怎么起：", file=sys.stderr)
            for hint in exc.diagnostics:
                print(f"  * {hint}", file=sys.stderr)
            print(
                "提示：--live 是测量工具，环境不可用时必须硬失败；offline 模式不依赖任何服务，"
                "可用 python scripts/run_evaluation.py 复算黄金集指标。",
                file=sys.stderr,
            )
            return EXIT_PREFLIGHT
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
    run_id = now.strftime("%Y%m%dT%H%M%SZ")
    zero_guard = mode == "live" and _is_all_zero(metrics)

    payload = {
        "schema_version": "1.0",
        "generated_at": now.isoformat(),
        "dataset": str(dataset_path),
        "mode": mode,
        "k": k,
        "notes": notes,
        "metrics": metrics,
        "provenance": {
            "run_id": run_id,
            "backend": mode,
            "script": "scripts/run_evaluation.py",
            "qdrant_endpoint": backend.get("qdrant_endpoint"),
            "qdrant_detail": backend.get("qdrant_detail"),
            "embedding_endpoint": backend.get("embedding_endpoint"),
            "embedding_model": backend.get("embedding_model"),
            "golden_set": {
                "path": str(dataset_path),
                "records": len(records),
                "queries": metrics["queries"],
            },
            "golden_set_path": str(dataset_path),
            "golden_count": len(records),
            "zero_guard": zero_guard,
            "zero_guard_rule": "live 模式下 macro recall=precision=f1 全为 0（无论 recall 是否返回了候选）",
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"eval_{run_id}.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    macro = metrics["macro"]
    micro = metrics["micro"]
    print("=" * 68)
    print(f"数据集 : {dataset_path}（{metrics['queries']} 条 query，k={k}，模式={mode}）")
    print(f"run_id : {run_id}")
    print(f"macro  : Recall@{k}={macro['recall']:.4f}  Precision@{k}={macro['precision']:.4f}  F1={macro['f1']:.4f}")
    print(f"micro  : TP={micro['tp']} FP={micro['fp']} FN={micro['fn']}  "
          f"Recall={micro['recall']:.4f}  Precision={micro['precision']:.4f}  F1={micro['f1']:.4f}")
    for row in metrics["per_query"]:
        print(f"  - {row['query_id']:<16} R={row['recall']:.4f} P={row['precision']:.4f} F1={row['f1']:.4f}")
    for note in notes:
        print(f"  [note] {note}")
    print(f"报告已写入：{out_path}")

    if zero_guard:
        print("[FAIL] live 指标全零（R=P=F1=0），判定为异常（疑似环境假绿），非 0 退出。", file=sys.stderr)
        print("       先确认 Qdrant 里有数据：python scripts/init_qdrant.py / 先跑一次 /resumes/ingest。", file=sys.stderr)
        print(f"       本次产物已标注 provenance.zero_guard=true：{out_path}", file=sys.stderr)
        return EXIT_ZERO_GUARD

    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
