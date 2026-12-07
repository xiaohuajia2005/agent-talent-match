"""P5 前端调用链路自检（不依赖 Streamlit，直接复用前端 ApiClient）。

用法（真实模式，需 Qdrant + Ollama + FastAPI 都在跑）：

    .\\.venv\\Scripts\\python.exe scripts\\web_smoke.py
    .\\.venv\\Scripts\\python.exe scripts\\web_smoke.py --no-approve --timeout 300

它做的是「前端会做的事」：上传简历 → 岗位入库 → 召回 → 精判 → 审批 → 查报告。
任何一步失败都会打印错误码并以非零退出码结束，便于 CI 或人工验收。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.web.api_client import ApiError, MatchApi  # noqa: E402


def _step(name: str) -> None:
    print(f"\n=== {name} ===")


def main() -> int:
    parser = argparse.ArgumentParser(description="P5 前端调用链路自检")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--resume", default=str(PROJECT_ROOT / "samples" / "live" / "resume-cn-strong.pdf"))
    parser.add_argument("--job", default=str(PROJECT_ROOT / "samples" / "live" / "job-backend-0001.json"))
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--no-approve", action="store_true", help="只跑到精判草稿，不提交审批")
    args = parser.parse_args()

    api = MatchApi(args.base_url, timeout=args.timeout)
    failures: list[str] = []

    def run(name: str, fn):
        _step(name)
        try:
            result = fn()
            print("  [OK]", json.dumps(result, ensure_ascii=False)[:400] if not isinstance(result, str) else result)
            return result
        except ApiError as exc:
            print("  [FAIL]", exc)
            failures.append(name)
            return None

    health = run("healthz", api.healthz)
    if health:
        print(f"  mock_llm={health.get('mock_llm')} mock_embedding={health.get('mock_embedding')}")

    resume_path = Path(args.resume)
    if not resume_path.exists():
        print(f"[FAIL] 简历样例不存在：{resume_path}")
        return 1
    ingest = run(
        "resumes/ingest",
        lambda: api.ingest_resume(resume_path.name, resume_path.read_bytes()),
    )

    job_path = Path(args.job)
    if not job_path.exists():
        print(f"[FAIL] 岗位样例不存在：{job_path}")
        return 1
    job = json.loads(job_path.read_text(encoding="utf-8"))
    run("jobs/ingest", lambda: api.ingest_job(job))

    recall = run("match/recall", lambda: api.recall(job=job, job_id=job["job_id"], limit=args.limit))
    if recall:
        candidates = recall.get("candidates") or []
        print(f"  召回 {len(candidates)} 个候选：" + "、".join(c.get("candidate_id", "?") for c in candidates))
        print(f"  硬过滤：{json.dumps(recall.get('filter'), ensure_ascii=False)}")

    analyze = run(
        "match/analyze",
        lambda: api.analyze(job["job_id"], job=job, limit=args.limit, eval_top_n=3),
    )
    thread_id = (analyze or {}).get("thread_id")
    if not thread_id:
        print("\n[结论] 链路中断在精判，后续步骤跳过。")
        return 1

    session = run("match/sessions", lambda: api.session(thread_id))
    if session:
        draft = session.get("draft") or {}
        print(f"  状态={session.get('status')} 草稿候选={len(draft.get('candidates') or [])}")
        for cand in draft.get("candidates") or []:
            print(
                f"    {cand.get('candidate_id')} counts={cand.get('verdict_counts')} "
                f"manual={cand.get('needs_manual_check')}"
            )

    if args.no_approve:
        print(f"\n[完成] 已停在待审状态：thread_id={thread_id}")
        return 1 if failures else 0

    run("match/review(approve)", lambda: api.review(thread_id, "approve", "web_smoke 自动审批"))
    session = run("match/sessions(after approve)", lambda: api.session(thread_id))
    report_id = (session or {}).get("report_id")
    if not report_id:
        print("\n[FAIL] approve 后会话里没有 report_id")
        return 1

    report = run("match/reports/{id}", lambda: api.report(report_id))
    if report:
        summary = report.get("summary") or {}
        print(
            f"  报告 {report_id} 审批={report.get('approval_status')} "
            f"best={summary.get('best_candidate_id')} best_score={summary.get('best_score')} "
            f"avg={summary.get('average_score')}"
        )
        for cand in report.get("candidates") or []:
            stats = cand.get("stats") or {}
            print(
                f"    {cand.get('candidate_id')} total={cand.get('total_score')} "
                f"reco={cand.get('recommendation')} "
                f"evidences={stats.get('verified_evidences')}/{stats.get('evidences')}"
            )

    run("match/reports?job_id=", lambda: api.reports(job["job_id"], limit=5))

    if failures:
        print("\n[结论] 失败步骤：" + "、".join(failures))
        return 1
    print(f"\n[结论] 全链路通过：thread_id={thread_id} report_id={report_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
