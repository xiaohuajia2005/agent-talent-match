"""评测面板：读 eval/reports 产物 + 触发既有 live 评测脚本（不新写评测逻辑）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import streamlit as st

from app.web.api_client import MatchApi
from app.web.config import PROJECT_ROOT, WebConfig
from app.web.display import (
    eval_metric_rows,
    eval_per_query_rows,
    fmt_ratio,
    fmt_score,
    load_eval_artifacts,
    metrics_snapshot_rows,
)


def _run_script(args: list[str], *, env_extra: dict[str, str], timeout: int = 900) -> tuple[int, str]:
    env = os.environ.copy()
    env.update(env_extra)
    try:
        proc = subprocess.run(  # noqa: S603 - 固定脚本 + 参数，无 shell
            [sys.executable, *args],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
    except subprocess.TimeoutExpired:
        return -1, f"超时（>{timeout}s）。可通过命令行手动跑：{' '.join(args)}"


def render(api: MatchApi, config: WebConfig) -> None:
    st.title("📈 评测面板")
    st.caption(
        "评测逻辑不变：live 模式直接复用 `scripts/run_evaluation.py --live`，指标口径来自 "
        "`app/evaluation/metrics.py` 与 `live_metrics.py`，这里只负责触发和可视化。"
    )

    artifacts = load_eval_artifacts(config.eval_dir)
    eval_items = [a for a in artifacts if a["kind"] == "eval"]
    metric_items = [a for a in artifacts if a["kind"] == "metrics"]

    tab_view, tab_run = st.tabs(["查看已有产物", "触发 live 评测"])

    # ---------------- 查看 ----------------
    with tab_view:
        if not artifacts:
            st.info(f"`{config.eval_dir}` 下还没有评测产物。先到右侧「触发 live 评测」跑一次。")
        else:
            if eval_items:
                st.subheader("召回评测（Recall@k / Precision / F1）")
                names = [a["name"] for a in eval_items]
                picked = st.selectbox("选择评测报告", names, key="eval_pick")
                item = next(a for a in eval_items if a["name"] == picked)
                payload = item["payload"]
                metrics = payload.get("metrics") or {}
                cols = st.columns(4)
                cols[0].metric("模式", payload.get("mode"))
                cols[1].metric("k", payload.get("k"))
                cols[2].metric("query 数", metrics.get("queries"))
                macro = metrics.get("macro") or {}
                cols[3].metric("Macro F1", fmt_score(macro.get("f1")))
                st.dataframe(eval_metric_rows(payload), hide_index=True)

                per_query = eval_per_query_rows(payload)
                if per_query:
                    st.dataframe(per_query, hide_index=True)
                if payload.get("notes"):
                    st.caption("备注：" + "；".join(payload["notes"]))

            if metric_items:
                st.subheader("精判质量快照（降级率 / 证据命中率 / 分数分布）")
                names = [a["name"] for a in metric_items]
                picked = st.selectbox("选择指标快照", names, key="metric_pick")
                item = next(a for a in metric_items if a["name"] == picked)
                payload = item["payload"]
                cols = st.columns(4)
                cols[0].metric("降级率（UNKNOWN）", fmt_ratio(payload.get("unknown_ratio")))
                cols[1].metric("证据命中率", fmt_ratio(payload.get("evidence_hit_rate")))
                cols[2].metric("人工复核比例", fmt_ratio(payload.get("needs_manual_check_ratio")))
                score = payload.get("score") or {}
                cols[3].metric("平均分", fmt_score(score.get("avg")))
                st.dataframe(metrics_snapshot_rows(payload), hide_index=True)

                detail = payload.get("candidates_detail") or []
                if detail:
                    st.dataframe(
                        [
                            {
                                "候选人": d.get("candidate_id"),
                                "报告": d.get("report_id"),
                                "总分": d.get("total_score"),
                                "等级": d.get("recommendation"),
                                "覆盖": fmt_ratio(d.get("coverage")),
                                "证据": f"{d.get('verified_evidences')}/{d.get('evidences')}",
                                "复核": "是" if d.get("needs_manual_check") else "否",
                            }
                            for d in detail
                        ],
                        hide_index=True,
                    )
            else:
                st.caption("还没有 `live_metrics_*.json`：触发评测时可以勾选「同时汇总指标」。")

    # ---------------- 触发 ----------------
    with tab_run:
        st.markdown("**触发一次 live 评测**")
        st.caption(
            "会真实调用 Qdrant + Ollama（+ DeepSeek，如果黄金集需要精判）。"
            "`--live` 需要 `RUN_EVALUATION=1`，这里自动注入。"
        )
        dataset = st.text_input(
            "黄金集路径",
            value=str(st.session_state.get("eval_dataset", config.default_dataset)),
        )
        col1, col2 = st.columns(2)
        k = col1.number_input("k（Recall@k 的截断）", min_value=1, max_value=50, value=10)
        limit = col2.number_input("每条 query 召回上限", min_value=1, max_value=50, value=20)
        with_metrics = st.checkbox("跑完同时汇总 live 指标（live_metrics.py）", value=True)
        confirmed = st.checkbox("我确认：会真实读写本地 Qdrant，并调用真实 LLM/Embedding", value=False)

        if st.button("开始评测", type="primary", disabled=not confirmed):
            if not Path(dataset).exists():
                st.error(f"黄金集不存在：{dataset}")
            else:
                st.session_state["eval_dataset"] = dataset
                with st.spinner("正在跑 run_evaluation.py --live …（可能 10s~几分钟）"):
                    code, log = _run_script(
                        ["scripts/run_evaluation.py", "--dataset", dataset, "--live", "--k", str(k), "--limit", str(limit)],
                        env_extra={"RUN_EVALUATION": "1"},
                    )
                st.session_state["eval_log"] = log
                if code == 0:
                    st.success("评测完成，产物已写入 eval/reports/")
                else:
                    st.error(f"评测失败（exit={code}），看下方日志。")

                if code == 0 and with_metrics:
                    with st.spinner("正在汇总 live_metrics …"):
                        mcode, mlog = _run_script(["scripts/live_metrics.py"], env_extra={})
                    st.session_state["metrics_log"] = mlog
                    if mcode == 0:
                        st.success("指标已汇总。")
                    else:
                        st.warning(f"指标汇总失败（exit={mcode}）")

                st.rerun()

        log = st.session_state.get("eval_log")
        if log:
            st.subheader("评测输出")
            st.code(log[-6000:], language=None)
        mlog = st.session_state.get("metrics_log")
        if mlog:
            st.subheader("指标输出")
            st.code(mlog[-4000:], language=None)

        st.divider()
        st.caption(
            "命令行等价写法：\n\n"
            "```powershell\n$env:RUN_EVALUATION = \"1\"\n"
            ".\\\\.venv\\\\Scripts\\\\python.exe scripts\\\\run_evaluation.py --dataset eval\\\\golden_set.live.json --live --k 10\n"
            "python scripts\\\\live_metrics.py\n```"
        )

    st.caption(f"产物目录：{config.eval_dir} · API {config.api_base_url}")
