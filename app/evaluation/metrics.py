"""召回-精判评测指标（P4，ADR-0006 §4）。

纯函数，不依赖 Qdrant / LLM / 数据集格式之外的任何东西：
- Recall@k    = |pred[:k] ∩ expected| / |expected|
- Precision@k = |pred[:k] ∩ expected| / |pred[:k]|
- F1          = 2PR / (P + R)（P+R=0 时记 0）
- macro       = 逐 query 指标的平均
- micro       = 先汇总 TP/FP/FN 再算 P/R/F1
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence


def _ids(values: Iterable[Any] | None) -> list[str]:
    seen: list[str] = []
    for value in values or []:
        text = str(value)
        if text and text not in seen:
            seen.append(text)
    return seen


def recall_at_k(predicted: Sequence[str], expected: Sequence[str], k: int) -> float:
    expected_ids = _ids(expected)
    if not expected_ids:
        return 0.0
    top = set(_ids(predicted)[:k])
    return len(top & set(expected_ids)) / len(expected_ids)


def precision_at_k(predicted: Sequence[str], expected: Sequence[str], k: int) -> float:
    top = _ids(predicted)[:k]
    if not top:
        return 0.0
    return len(set(top) & set(_ids(expected))) / len(top)


def f1_score(precision: float, recall: float) -> float:
    if precision + recall <= 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def _round(value: float) -> float:
    return round(float(value), 4)


def evaluate_records(records: Sequence[dict[str, Any]], *, k: int = 10) -> dict[str, Any]:
    """逐 query 计算 + macro/micro 汇总。predictions 缺省视为空列表。"""

    per_query: list[dict[str, Any]] = []
    tp_total = fp_total = fn_total = 0

    for index, record in enumerate(records, start=1):
        query_id = str(record.get("query_id") or record.get("job_id") or f"q{index}")
        expected = _ids(record.get("expected_candidates"))
        predicted = _ids(record.get("predicted_candidates"))
        top = predicted[:k]

        tp = len(set(top) & set(expected))
        fp = len(top) - tp
        fn = len(expected) - tp
        tp_total += tp
        fp_total += fp
        fn_total += fn

        recall = recall_at_k(predicted, expected, k)
        precision = precision_at_k(predicted, expected, k)
        per_query.append(
            {
                "query_id": query_id,
                "job_id": record.get("job_id"),
                "expected": expected,
                "predicted_top_k": top,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "recall": _round(recall),
                "precision": _round(precision),
                "f1": _round(f1_score(precision, recall)),
            }
        )

    count = len(per_query)
    macro_recall = _round(sum(q["recall"] for q in per_query) / count) if count else 0.0
    macro_precision = _round(sum(q["precision"] for q in per_query) / count) if count else 0.0
    macro_f1 = _round(sum(q["f1"] for q in per_query) / count) if count else 0.0

    micro_recall = tp_total / (tp_total + fn_total) if (tp_total + fn_total) else 0.0
    micro_precision = tp_total / (tp_total + fp_total) if (tp_total + fp_total) else 0.0

    return {
        "k": int(k),
        "queries": count,
        "macro": {
            "recall": macro_recall,
            "precision": macro_precision,
            "f1": macro_f1,
        },
        "micro": {
            "tp": tp_total,
            "fp": fp_total,
            "fn": fn_total,
            "recall": _round(micro_recall),
            "precision": _round(micro_precision),
            "f1": _round(f1_score(micro_precision, micro_recall)),
        },
        "per_query": per_query,
    }
