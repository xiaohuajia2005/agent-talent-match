#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真实链路第 1 步：把样例简历 / 岗位写进正在运行的 API（含真实 embedding + Qdrant）。

只依赖标准库，避免为了上传一个 PDF 再装 requests/httpx。

用法（服务已启动在 127.0.0.1:8080）：
    python scripts/live_ingest.py --job samples/live/job-backend-0001.json
    python scripts/live_ingest.py --resume samples/live/resume-backend-0001.pdf
    python scripts/live_ingest.py --job ... --resume ...

单独跑 --recall 做一次真实召回自检（用于确认 Qdrant 里向量可检索）：
    python scripts/live_ingest.py --recall-job samples/live/job-backend-0001.json --k 10
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _post_json(url: str, payload: dict, timeout: float = 120.0) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    return _send(req, timeout)


def _post_file(url: str, path: Path, timeout: float = 300.0) -> dict:
    boundary = f"----atm{uuid.uuid4().hex}"
    filename = path.name
    ctype = mimetypes.guess_type(filename)[0] or "application/pdf"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head + path.read_bytes() + tail
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    return _send(req, timeout)


def _send(req: urllib.request.Request, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        print(f"[FAIL] HTTP {exc.code} {req.full_url}\n{detail}")
        raise SystemExit(1)
    except urllib.error.URLError as exc:
        print(f"[FAIL] 连不上 {req.full_url}：{exc.reason}（服务启动了吗？）")
        raise SystemExit(1)


def main() -> int:
    parser = argparse.ArgumentParser(description="真实链路：样例数据入库 / 召回自检")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--job", default=None, help="结构化 job JSON 文件路径")
    parser.add_argument("--resume", default=None, help="简历 PDF 文件路径")
    parser.add_argument("--recall-job", default=None, help="只做召回自检用的 job JSON")
    parser.add_argument("--k", type=int, default=10)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")

    if args.recall_job:
        job = json.loads(Path(args.recall_job).read_text(encoding="utf-8"))
        result = _post_json(f"{base}/match/recall", {"job": job, "limit": args.k})
        items = result.get("candidates") or []
        print(f"[OK] 召回 {len(items)} 个候选人（real embedding + Qdrant）")
        for item in items:
            scores = item.get("vector_scores") or {}
            print(
                f"  - rank={item.get('rank')} {item.get('candidate_id')} "
                f"rrf={item.get('rrf_score')} vectors_matched={item.get('vectors_matched')} "
                f"chunks={len(item.get('chunks') or [])} 各路相似度={scores}"
            )
        return 0

    if args.job:
        job = json.loads(Path(args.job).read_text(encoding="utf-8"))
        result = _post_json(f"{base}/jobs/ingest", job)
        print(f"[OK] 岗位入库 job_id={result.get('job_id')}")
        print(f"     vectors={result.get('vectors') or result.get('vector_names') or '(见返回体)'}")
        print(f"     完整返回：{json.dumps(result, ensure_ascii=False)[:600]}")

    if args.resume:
        result = _post_file(f"{base}/resumes/ingest", Path(args.resume))
        print(f"[OK] 简历入库 candidate_id={result.get('candidate_id')}")
        print(f"     完整返回：{json.dumps(result, ensure_ascii=False)[:600]}")

    if not args.job and not args.resume:
        parser.print_help()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
