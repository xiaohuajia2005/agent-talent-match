#!/usr/bin/env bash
# P6 最小演示：样例简历 + 样例岗位 → 上传 → 召回 → 精判 → 人工审批 → 报告
# 依赖：bash / curl / python（不需要绘画 API，不跑前端）
# 用法：
#   bash scripts/demo.sh                      # 默认连 http://127.0.0.1:8000
#   API=http://127.0.0.1:8000 bash scripts/demo.sh
#   RUN_DEMO_EVAL=1 bash scripts/demo.sh      # 额外跑一次 --live 评测（需要 RUN_EVALUATION=1 与真实 Qdrant）
set -euo pipefail

API="${API:-http://127.0.0.1:8000}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PY:-python}"
JOB_FILE="$ROOT/samples/job-backend-0001.json"
RESUME="$ROOT/samples/resume-strong.pdf"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

say() { printf '\n== %s\n' "$1"; }

say "0/6 健康检查"
curl -sS "$API/healthz" -o "$WORK/health.json"
"$PY" -c "import json,sys;d=json.load(open(sys.argv[1]));print('status=%s app=%s mock_llm=%s' % (d['status'],d['app'],d['mock_llm']))" "$WORK/health.json"

say "1/6 简历入库（多路向量 + 原文分块）"
curl -sS -F "file=@$RESUME" "$API/resumes/ingest" -o "$WORK/resume.json"
"$PY" - "$WORK/resume.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
print("candidate_id=%s chunks=%s" % (d.get("candidate_id"), len(d.get("chunks") or [])))
PY

say "2/6 岗位入库（结构化 4 路向量）"
curl -sS -H "Content-Type: application/json" -d @"$JOB_FILE" "$API/jobs/ingest" -o "$WORK/job.json"
JOB_ID="$("$PY" -c "import json,sys;print(json.load(open(sys.argv[1],encoding='utf-8'))['job_id'])" "$WORK/job.json")"
echo "job_id=$JOB_ID"

say "3/6 多路召回 + RRF"
"$PY" - "$JOB_FILE" "$WORK/recall_req.json" <<'PY'
import json, sys
job = json.load(open(sys.argv[1], encoding="utf-8"))
json.dump({"job": job, "include_chunks": True, "limit": 10},
          open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
PY
curl -sS -H "Content-Type: application/json" -d @"$WORK/recall_req.json" "$API/match/recall" -o "$WORK/recall.json"
"$PY" - "$WORK/recall.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
rows = [(c.get("candidate_id"), round(float(c.get("score") or 0), 4)) for c in d.get("candidates", [])]
print("candidates=%s %s" % (len(rows), rows[:5]))
print("degraded_reason=%s" % (d.get("degraded_reason"),))
PY

say "4/6 精判（LangGraph 在 human_review 前中断）"
curl -sS -H "Content-Type: application/json" -d @"$WORK/recall_req.json" "$API/match/analyze/$JOB_ID" -o "$WORK/analyze.json"
THREAD_ID="$("$PY" - "$WORK/analyze.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
cands = d.get("candidates") or []
print(d.get("thread_id") or "")
print("  status=%s candidates=%s needs_manual_check=%s" % (
    d.get("status"), len(cands), d.get("needs_manual_check")), file=sys.stderr)
PY
)"
[ -n "$THREAD_ID" ] || { echo "精判未返回 thread_id，终止"; exit 1; }
echo "thread_id=$THREAD_ID"

say "5/6 人工审批 approve → finalize"
curl -sS -H "Content-Type: application/json" -d '{"decision":"approve"}' \
     "$API/match/review/$THREAD_ID" -o "$WORK/review.json"
REPORT_ID="$("$PY" -c "import json,sys;d=json.load(open(sys.argv[1],encoding='utf-8'));print(d.get('report_id') or '')" "$WORK/review.json")"
[ -n "$REPORT_ID" ] || { echo "审批未返回 report_id，终止"; exit 1; }
echo "report_id=$REPORT_ID"

say "6/6 报告（evidence + verified + score_breakdown）"
curl -sS "$API/match/reports/$REPORT_ID" -o "$WORK/report.json"
"$PY" - "$WORK/report.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1], encoding="utf-8"))
stats = r.get("stats") or {}
print("score=%s status=%s" % (r.get("score"), r.get("status")))
print("requirements=%s scored=%s unknown=%s coverage=%s" % (
    stats.get("requirements"), stats.get("scored"), stats.get("unknown"), stats.get("coverage")))
print("evidences=%s verified=%s" % (stats.get("evidences"), stats.get("verified_evidences")))
for c in r.get("candidates", []):
    print("- %s score=%s flags=%s" % (c.get("candidate_id"), c.get("score"), (c.get("risk_flags") or [])[:3]))
    for s in (c.get("requirement_scores") or [])[:2]:
        ev = (s.get("evidences") or [{}])[0]
        print("    %s %s weight=%s verified=%s quote=%s" % (
            s.get("requirement_id"), s.get("verdict"), s.get("weight"),
            ev.get("verified"), (ev.get("quote") or "")[:40]))
PY

if [ "${RUN_DEMO_EVAL:-0}" = "1" ]; then
  say "附加：召回评测（--live）"
  RUN_EVALUATION=1 "$PY" "$ROOT/scripts/run_evaluation.py" --live --k 10 --out "$ROOT/eval/reports"
  say "附加：证据/精判指标"
  "$PY" "$ROOT/scripts/live_metrics.py" --out "$ROOT/eval/reports"
fi

printf '\n完成：thread_id=%s report_id=%s\n' "$THREAD_ID" "$REPORT_ID"
