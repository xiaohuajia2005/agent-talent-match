"""评测面板：批量验证召回与打分指标；触发逻辑仍复用既有脚本。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import streamlit as st

from app.web.api_client import MatchApi
from app.web.components import page, quality, section
from app.web.config import PROJECT_ROOT, WebConfig
from app.web.quality import quality_snapshot
from app.web.progress import run_with_status, stage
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
        return -1, f"超时（>{timeout}s）。可改用命令行：{' '.join(args)}"


def render(api: MatchApi, config: WebConfig) -> None:
    page(
        "评测面板",
        "批量验证召回与打分效果：一次跑完黄金集，看命中率、误召情况与精判质量。",
        "Step 5 · 效果",
        step="eval",
        done=("upload", "recall", "judge", "review", "report"),
    )

    artifacts = load_eval_artifacts(config.eval_dir)
    eval_items = [a for a in artifacts if a["kind"] == "eval"]
    metric_items = [a for a in artifacts if a["kind"] == "metrics"]

    section("质量指标", "四张卡片只填有出处的数据；后端没输出的项一律标注「数据未接入」。")
    quality(
        quality_snapshot(
            st.session_state.get("session"),
            st.session_state.get("report"),
        )
    )

    section("指标怎么看", "两类指标分别回答「找得全不全」和「判得准不准」。")
    c1, c2, c3 = st.columns(3)
    c1.markdown("**召回质量**\n\nRecall@k / Precision / F1：黄金集里该找到的人有没有被找到。")
    c2.markdown("**精判质量**\n\n降级率（UNKNOWN 占比）、证据命中率、人工复核比例。")
    c3.markdown("**产物来源**\n\n`run_evaluation.py --live` 与 `live_metrics.py` 写到 `eval/reports/`。")

    tab_view, tab_run = st.tabs(["查看结果", "运行评测"])

    with tab_view:
        if not artifacts:
            st.info("还没有评测产物：切到「运行评测」跑一次，或从命令行执行。")
        else:
            if eval_items:
                st.markdown("**召回评测**")
                picked = st.selectbox("评测报告", [a["name"] for a in eval_items], key="eval_pick")
                payload = next(a for a in eval_items if a["name"] == picked)["payload"]
                metrics = payload.get("metrics") or {}
                macro = metrics.get("macro") or {}
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("模式", payload.get("mode"))
                m2.metric("k", payload.get("k"))
                m3.metric("query 数", metrics.get("queries"))
                m4.metric("Macro F1", fmt_score(macro.get("f1")))
                st.dataframe(eval_metric_rows(payload), hide_index=True, width="stretch")

                per_query = eval_per_query_rows(payload)
                if per_query:
                    with st.expander("逐条 query 明细", expanded=False):
                        st.dataframe(per_query, hide_index=True, width="stretch")
                if payload.get("notes"):
                    st.caption("备注：" + "；".join(payload["notes"]))

            if metric_items:
                st.markdown("**精判质量快照**")
                picked = st.selectbox("指标快照", [a["name"] for a in metric_items], key="metric_pick")
                payload = next(a for a in metric_items if a["name"] == picked)["payload"]
                score = payload.get("score") or {}
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("降级率（UNKNOWN）", fmt_ratio(payload.get("unknown_ratio")))
                m2.metric("证据命中率", fmt_ratio(payload.get("evidence_hit_rate")))
                m3.metric("人工复核比例", fmt_ratio(payload.get("needs_manual_check_ratio")))
                m4.metric("平均分", fmt_score(score.get("avg")))
                st.dataframe(metrics_snapshot_rows(payload), hide_index=True, width="stretch")

                detail = payload.get("candidates_detail") or []
                if detail:
                    with st.expander("候选人明细", expanded=False):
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
                            width="stretch",
                        )
            else:
                st.caption("还没有精判质量快照：运行评测时勾选「同时汇总指标」即可生成。")

    with tab_run:
        st.markdown("**运行一次 live 评测**")
        st.caption("会真实调用 Qdrant + Ollama（必要时含 LLM），耗时约 10s 到几分钟。")
        dataset = st.text_input("黄金集路径", value=str(st.session_state.get("eval_dataset", config.default_dataset)))
        col1, col2 = st.columns(2)
        k = col1.number_input("k（Recall@k 截断）", 1, 50, 10)
        limit = col2.number_input("每条 query 召回上限", 1, 50, 20)
        with_metrics = st.checkbox("跑完同时汇总精判指标", value=True)
        confirmed = st.checkbox("确认：允许真实读写本地 Qdrant 并调用真实模型", value=False)

        if st.button("开始评测", type="primary", disabled=not confirmed):
            if not Path(dataset).exists():
                st.error(f"黄金集不存在：{dataset}")
            else:
                st.session_state["eval_dataset"] = dataset
                with st.status("运行 live 评测", expanded=True) as box:
                    stage(box, "① 召回黄金集（真实 Qdrant + bge-m3）")
                    code, log = run_with_status(
                        box,
                        lambda: _run_script(
                            ["scripts/run_evaluation.py", "--dataset", dataset, "--live", "--k", str(k), "--limit", str(limit)],
                            env_extra={"RUN_EVALUATION": "1"},
                        ),
                        label="② 正在跑 run_evaluation.py --live",
                        tick=1.0,
                    )
                    st.session_state["eval_log"] = log
                    if code == 0:
                        stage(box, "③ 产物已写入 eval/reports/", done=True)
                        box.update(label="评测完成", state="complete", expanded=False)
                    else:
                        box.update(label=f"评测失败（exit={code}）", state="error", expanded=True)
                        st.error(f"评测失败（exit={code}）")

                    if code == 0 and with_metrics:
                        stage(box, "④ 汇总精判指标（live_metrics.py）")
                        mcode, mlog = run_with_status(
                            box,
                            lambda: _run_script(["scripts/live_metrics.py"], env_extra={}),
                            label="正在汇总精判指标",
                            tick=1.0,
                        )
                        st.session_state["metrics_log"] = mlog
                        if mcode != 0:
                            st.warning(f"指标汇总失败（exit={mcode}）")
                st.rerun()

        log = st.session_state.get("eval_log")
        if log:
            with st.expander("评测输出", expanded=True):
                st.code(log[-6000:], language=None)
        mlog = st.session_state.get("metrics_log")
        if mlog:
            with st.expander("指标输出", expanded=False):
                st.code(mlog[-4000:], language=None)
