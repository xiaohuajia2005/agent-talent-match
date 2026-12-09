"""体检脚本：确认 S3 / R2 配置真的能用，并可选地建桶 + 下发 CORS。

    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py            # 只读：列桶、列对象
    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py --create-bucket
    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py --set-cors --origin http://localhost:8502
    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py --put samples\\live\\resume-cn-strong.pdf

读的是 .env / 环境变量里的 S3_* 五项，和线上代码同一条路径（build_storage），
所以这里通过 = 应用侧也能通过。Cloudflare R2 不返回 ListBuckets，列桶失败是正常的，
脚本会跳过并直接查目标桶。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.storage import build_storage  # noqa: E402


def _cors_rule(origins: list[str]) -> dict:
    return {
        "CORSRules": [
            {
                "AllowedOrigins": origins,
                "AllowedMethods": ["GET", "HEAD"],
                "AllowedHeaders": ["*"],
                "ExposeHeaders": ["Content-Length", "Content-Range", "ETag", "Accept-Ranges"],
                "MaxAgeSeconds": 3600,
            }
        ]
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S3/R2 连通性与权限体检")
    ap.add_argument("--create-bucket", action="store_true", help="桶不存在时创建")
    ap.add_argument("--set-cors", action="store_true", help="下发允许 iframe 跨域读的 CORS")
    ap.add_argument("--origin", action="append", default=[], help="允许的来源，可重复")
    ap.add_argument("--put", default="", help="上传一个本地文件做写入测试")
    args = ap.parse_args(argv)

    settings = get_settings()
    storage = build_storage(settings)
    if storage is None:
        print("未配置对象存储：S3_ENDPOINT_URL / S3_ACCESS_KEY / S3_SECRET_KEY / S3_BUCKET_NAME 缺项")
        return 2

    client = storage._boto()  # 同一个 boto3 客户端，脚本只读不改
    bucket = storage.bucket
    print(f"endpoint = {settings.s3_endpoint_url}")
    print(f"bucket   = {bucket}")
    print(f"region   = {settings.s3_region}")
    print(f"public   = {settings.s3_public_domain or '(未配，走 15 分钟签名 URL)'}")

    try:
        names = [b["Name"] for b in client.list_buckets().get("Buckets", [])]
        print(f"list_buckets ok，共 {len(names)} 个桶；目标桶{'存在' if bucket in names else '不在列表里'}")
    except Exception as exc:  # R2 不支持 ListBuckets，属预期
        print(f"list_buckets 不可用（R2 常态，忽略）：{type(exc).__name__}")

    try:
        client.head_bucket(Bucket=bucket)
        print("head_bucket ok")
    except Exception as exc:
        print(f"head_bucket 失败：{type(exc).__name__}: {exc}")
        if not args.create_bucket:
            print("提示：加 --create-bucket 让脚本建桶（R2 也可在控制台建）")
            return 1
        client.create_bucket(Bucket=bucket)
        print("已创建桶")

    if args.set_cors:
        origins = args.origin or [
            "http://localhost:8502",
            "http://127.0.0.1:8502",
        ]
        client.put_bucket_cors(Bucket=bucket, CORSConfiguration=_cors_rule(origins))
        print(f"CORS 已下发，允许来源：{origins}")

    if args.put:
        data = Path(args.put).read_bytes()
        stored = storage.upload_file(data, Path(args.put).name)
        print(f"put ok：{stored.key}  {stored.size_bytes}B")
        print(f"  本次可访问：{stored.url}")
        print(f"  永久公开址：{stored.public_url or '(未配 S3_PUBLIC_DOMAIN)'}")

    try:
        resp = client.list_objects_v2(Bucket=bucket, MaxKeys=20)
        objs = resp.get("Contents", [])
        print(f"list_objects ok，前 20 条里 {len(objs)} 个对象")
        for obj in objs:
            print(f"  {obj['Key']}  {obj['Size']}B")
    except Exception as exc:
        print(f"list_objects 失败：{type(exc).__name__}: {exc}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
