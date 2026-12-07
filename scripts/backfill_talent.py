"""一次性补档脚本：把已在 Qdrant 里的候选人补进人才库，并回填本地简历原件。

背景：P6.6 前端改造把「人才档案 / 简历原件 / 人工备注」落到 sqlite，
但改造前入库的历史候选人没有这些记录。本脚本幂等，可重复执行：
1. 从 Qdrant 候选人集合补齐缺失档案（姓名、城市、年限、学历、技能、校招/社招）；
2. 若本地样本目录里能找到同名的 PDF（按 `source_file` 匹配），把原件写进 `resume_files`。

用法：
    python scripts/backfill_talent.py            # 只补档，不写库详情
    python scripts/backfill_talent.py --dry-run  # 只打印将要做什么
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.report.store import resolve_db_path  # noqa: E402
from app.talent.catalog import QdrantCatalog, sync_profiles  # noqa: E402
from app.talent.store import TalentStore  # noqa: E402

PDF_ROOTS = (PROJECT_ROOT / "samples", PROJECT_ROOT / "data" / "uploads", PROJECT_ROOT / "examples")


def find_pdf(filename: str) -> Path | None:
    if not filename:
        return None
    target = Path(filename).name
    for root in PDF_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.pdf"):
            if path.name == target:
                return path
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="补人才库档案与简历原件")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写库")
    args = parser.parse_args()

    db_path = resolve_db_path()
    store = TalentStore(db_path)
    print(f"人才库：{db_path}")

    try:
        catalog = QdrantCatalog()
        created = sync_profiles(store, catalog)
    except Exception as exc:  # noqa: BLE001 - 脚本层明确报错，不静默
        print(f"[失败] 无法从 Qdrant 补档：{exc}")
        return 2
    print(f"补齐档案：{created} 人")

    backfilled = 0
    for profile in store.list_profiles():
        cid = profile["candidate_id"]
        if store.resume_meta(cid):
            continue
        pdf = find_pdf(profile.get("source_file") or "")
        if pdf is None:
            print(f"  - {cid} {profile['name']}：找不到原件，跳过（可在详情页补传）")
            continue
        print(f"  + {cid} {profile['name']}：回填 {pdf.relative_to(PROJECT_ROOT)}")
        if not args.dry_run:
            store.save_resume(cid, pdf.read_bytes(), filename=pdf.name, content_type="application/pdf")
        backfilled += 1
    print(f"回填原件：{backfilled} 份")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
