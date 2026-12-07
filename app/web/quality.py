"""质量指标：只从「后端返回的会话/报告」或「eval/reports 下的评测产物」取数。

规矩（见 docs/frontend-style.md §5.8）：
- 有数据 → 显示数字 + 来源文件名；
- 没数据 → 显示 `数据未接入`，**绝不硬编码假数字**。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "eval" / "reports"


def _iter_candidates(*payloads: Any) -> Iterable[dict[str, Any]]:
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for key in ("candidates",):
            block = payload.get(key)
            if isinstance(block, dict):
                block = block.get("candidates")
            if isinstance(block, list):
                for item in block:
                    if isinstance(item, dict):
                        yield item
        draft = payload.get("draft")
        if isinstance(draft, dict):
            for item in draft.get("candidates") or []:
                if isinstance(item, dict):
                    yield item


def verified_counts(*payloads: Any) -> tuple[int, int]:
    """统计证据回查结果：(verified=True, verified=False)。"""
    verified = unverified = 0
    seen: set[tuple[str, str]] = set()
    for candidate in _iter_candidates(*payloads):
        rows = list(candidate.get("requirement_scores") or []) + list(candidate.get("requirement_verdicts") or [])
        for item in rows:
            if not isinstance(item, dict):
                continue
            for evidence in item.get("evidences") or []:
                if not isinstance(evidence, dict):
                    continue
                key = (str(evidence.get("chunk_id")), str(evidence.get("start_offset")))
                if key in seen:
                    continue
                seen.add(key)
                flag = evidence.get("verified")
                if flag is True:
                    verified += 1
                elif flag is False:
                    unverified += 1
    return verified, unverified


def _newest(directory: Path, pattern: str) -> Path | None:
    try:
        files = sorted(directory.glob(pattern))
    except OSError:
        return None
    return files[-1] if files else None


def _load_json(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}


def read_eval_summary(reports_dir: Path | None = DEFAULT_REPORTS_DIR) -> dict[str, Any]:
    """读最新的 eval_*.json 与 live_metrics_*.json，返回已解析的摘要（读不到就是空 dict）。"""
    directory = Path(reports_dir) if reports_dir else DEFAULT_REPORTS_DIR
    eval_file = _newest(directory, "eval_*.json")
    live_file = _newest(directory, "live_metrics_*.json")
    eval_payload = _load_json(eval_file)
    live_payload = _load_json(live_file)
    metrics = eval_payload.get("metrics") or {}
    macro = metrics.get("macro") or {}
    return {
        "eval_file": eval_file.name if eval_file else None,
        "live_file": live_file.name if live_file else None,
        "mode": eval_payload.get("mode"),
        "recall": macro.get("recall"),
        "precision": macro.get("precision"),
        "f1": macro.get("f1"),
        "queries": metrics.get("queries"),
        "evidence_hit_rate": live_payload.get("evidence_hit_rate"),
        "verified_evidences": (live_payload.get("counts") or {}).get("verified_evidences"),
        "evidences": (live_payload.get("counts") or {}).get("evidences"),
        "unknown_ratio": live_payload.get("unknown_ratio"),
        "generated_at": live_payload.get("generated_at") or eval_payload.get("generated_at"),
    }


def _percent(part: float | int | None, whole: float | int | None) -> str | None:
    try:
        part_f, whole_f = float(part), float(whole)
    except (TypeError, ValueError):
        return None
    if whole_f <= 0:
        return None
    return f"{part_f / whole_f * 100:.1f}%"


def quality_snapshot(
    session: dict[str, Any] | None = None,
    report: dict[str, Any] | None = None,
    *,
    reports_dir: Path | None = DEFAULT_REPORTS_DIR,
) -> list[dict[str, Any]]:
    """四项质量指标；拿不到数据就标记 available=False。"""
    summary = read_eval_summary(reports_dir)
    verified, unverified = verified_counts(session, report)
    total = verified + unverified

    if total:
        pass_rate = f"{verified / total * 100:.1f}%"
        pass_source = "来源：当前会话"
        dist_value = f"{verified} / {unverified}"
        dist_source = "来源：当前会话（已核验 / 未通过）"
    elif summary.get("evidence_hit_rate") is not None and summary.get("evidences"):
        pass_rate = f"{float(summary['evidence_hit_rate']) * 100:.1f}%"
        pass_source = f"来源：{summary.get('live_file')}"
        dist_value = f"{summary.get('verified_evidences')} / {(summary.get('evidences') or 0) - (summary.get('verified_evidences') or 0)}"
        dist_source = "来源：live_metrics（全部证据）"
    else:
        pass_rate = None
        pass_source = "数据未接入：跑一次 scripts/run_evaluation.py 或完成一次精判"
        dist_value = None
        dist_source = "数据未接入"

    return [
        {
            "key": "evidence_pass_rate",
            "label": "证据核验通过率",
            "value": pass_rate,
            "source": pass_source,
            "available": pass_rate is not None,
        },
        {
            "key": "verdict_accuracy",
            "label": "判定准确率",
            "value": None,
            "source": "数据未接入：缺人工标注的判定黄金集（backlog P2-06）",
            "available": False,
        },
        {
            "key": "avg_latency",
            "label": "平均时延",
            "value": None,
            "source": "数据未接入：后端暂未采集逐次耗时（backlog P5-10）",
            "available": False,
        },
        {
            "key": "verified_distribution",
            "label": "verified 分布（通过 / 未通过）",
            "value": dist_value,
            "source": dist_source if dist_value else "数据未接入",
            "available": dist_value is not None,
        },
    ]
