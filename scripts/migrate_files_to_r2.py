"""把本地 sqlite 里的简历 BLOB 迁到 S3 兼容对象存储（Cloudflare R2 / S3 / MinIO）。

用法（项目根目录下）：

    .\\ .venv\\Scripts\\python.exe scripts\\migrate_files_to_r2.py --dry-run      # 只统计，不上传
    .\\ .venv\\Scripts\\python.exe scripts\\migrate_files_to_r2.py                 # 真上传，成功后清空 BLOB
    .\\ .venv\\Scripts\\python.exe scripts\\migrate_files_to_r2.py --keep-local    # 上传但保留本地副本
    .\\ .venv\\Scripts\\python.exe scripts\\migrate_files_to_r2.py --limit 3      # 只迁前 3 条，先试水

设计口径：
- 幂等：已经有 object_key 的行跳过，重复执行不会重复上传；
- 单条失败不中断：失败的行保持原样（BLOB 还在），最后按失败数给非 0 退出码；
- 未配置 S3_* 直接 exit 2，并打印需要哪四个变量 —— 不猜测、不偷偷跳过；
- 迁移成功后 `resume_files.content` 写成空 BLOB，库体积会立刻降下来。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.report.store import resolve_db_path  # noqa: E402
from app.storage import StorageError, build_storage  # noqa: E402
from app.talent.store import TalentStore  # noqa: E402

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_NOT_CONFIGURED = 2


def _fmt_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{n}B"


def migrate(*, db_path: str | Path | None = None, dry_run: bool = False,
            limit: int | None = None, keep_local: bool = False) -> int:
    settings = get_settings()
    storage = build_storage(settings)
    if storage is None:
        print("未配置对象存储，什么都没做。")
        print("需要这四项（缺一不可）：S3_ENDPOINT_URL / S3_ACCESS_KEY / S3_SECRET_KEY / S3_BUCKET_NAME")
        print("可选：S3_PUBLIC_DOMAIN（配了才会写永久公开 URL，否则每次请求现签 15 分钟）")
        return EXIT_NOT_CONFIGURED

    path = db_path or resolve_db_path()
    store = TalentStore(path)
    rows = store.local_resume_rows(limit=limit)
    total_bytes = sum(len(r["content"] or b"") for r in rows)

    print(f"数据库：{path}")
    print(f"待迁移：{len(rows)} 条，共 {_fmt_bytes(total_bytes)}")
    if not rows:
        print("没有需要迁移的简历（都已经在云端，或库里本来就没有原件）。")
        return EXIT_OK
    if dry_run:
        for row in rows:
            print(f"  [dry-run] {row['candidate_id']}  {row['filename']}  {_fmt_bytes(len(row['content'] or b''))}")
        print("dry-run 结束：没有上传、没有改库。")
        return EXIT_OK

    ok = failed = 0
    for row in rows:
        cid = row["candidate_id"]
        try:
            stored = storage.upload_file(
                row["content"] or b"",
                row["filename"],
                content_type=row.get("content_type") or "application/pdf",
            )
        except StorageError as exc:
            failed += 1
            print(f"  [FAIL] {cid}  {exc}")
            continue
        store.update_resume_storage(
            cid,
            object_key=stored.key,
            public_url=stored.public_url,
            storage_backend=stored.backend,
            drop_content=not keep_local,
        )
        ok += 1
        print(f"  [ OK ] {cid}  {stored.key}  ->  {stored.public_url or stored.url[:60]}…")

    print(f"完成：成功 {ok} 条，失败 {failed} 条；本地 BLOB {'保留' if keep_local else '已清空'}")
    if ok and not keep_local:
        _vacuum(path)
        print("已 VACUUM：sqlite 文件体积已实际回收")
    return EXIT_OK if failed == 0 else EXIT_PARTIAL


def _vacuum(db_path: str | Path) -> None:
    """清空 BLOB 只释放空闲页，文件不变小；VACUUM 才是真正落盘回收。"""
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("VACUUM")
        conn.commit()
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把本地简历 BLOB 迁到 S3 兼容对象存储")
    parser.add_argument("--db", default="", help="业务库路径，默认取 SQLITE_PATH / REPORT_DB_PATH")
    parser.add_argument("--dry-run", action="store_true", help="只打印待迁移清单")
    parser.add_argument("--limit", type=int, default=0, help="最多迁几条（0 = 全部）")
    parser.add_argument("--keep-local", action="store_true", help="上传后保留本地 BLOB 副本")
    args = parser.parse_args(argv)

    return migrate(
        db_path=args.db or None,
        dry_run=args.dry_run,
        limit=args.limit or None,
        keep_local=args.keep_local,
    )


if __name__ == "__main__":
    raise SystemExit(main())
