"""体检脚本：确认对象存储配置真的能用，可选建桶 + 下发 CORS + 写测试对象。

    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py            # 只读：连得上吗、桶里有啥
    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py --create-bucket
    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py --set-cors --origin http://localhost:8502
    .\\.venv\\Scripts\\python.exe scripts\\check_s3.py --put

读的是 .env / 环境变量里的 S3_* 五项，和线上代码同一条路径（build_storage → 自动选 S3 或 OSS），
所以这里通过 = 应用侧也能通过。

两个后端的差异（脚本会打印实际用的是哪个）：
- 标准 S3（R2 / AWS / MinIO / moto）：boto3，列表与 CORS 都是标准 API；
- 阿里云 OSS：原生 V1 签名（`?OSSAccessKeyId=&Expires=&Signature=`），boto3 的预签名在 OSS 上会 403。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.storage import OssStorageClient, StorageError, build_storage, resolve_provider  # noqa: E402

DEFAULT_ORIGINS = ["http://localhost:8502", "http://127.0.0.1:8502"]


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


def _print_header(settings, provider: str, storage) -> None:
    print(f"provider = {provider}（{type(storage).__name__}）")
    print(f"endpoint = {settings.s3_endpoint_url}")
    print(f"bucket   = {settings.s3_bucket_name}")
    if provider == "oss":
        print(f"region   = 由 endpoint 决定（{storage.host}）")
    else:
        print(f"region   = {settings.s3_region}")
    print(f"public   = {settings.s3_public_domain or '(未配，走签名 URL)'}")


def _check_oss(storage: OssStorageClient, settings, args) -> int:
    try:
        storage.head_bucket()
        print("head_bucket ok（能列对象 = AK 有读权限、桶名与 endpoint 匹配）")
    except StorageError as exc:
        print(f"head_bucket 失败：{exc}")
        if not args.create_bucket:
            print("提示：加 --create-bucket 让脚本建桶（也可在 OSS 控制台建，注意选对 region）")
            return 1
        try:
            storage.create_bucket()
            print("已创建桶")
            storage.head_bucket()
            print("head_bucket ok")
        except StorageError as exc2:
            print(f"建桶/复查失败：{exc2}")
            return 1

    if args.set_cors:
        origins = args.origin or DEFAULT_ORIGINS
        try:
            storage.set_bucket_cors(origins)
            print(f"CORS 已下发，允许来源：{origins}")
        except StorageError as exc:
            print(f"CORS 下发失败：{exc}")
            print("可改在 OSS 控制台 → 桶 → 数据安全 → 跨域设置 里手填（见 docs/storage.md §3）")
            return 1

    if args.put:
        data = Path(args.put).read_bytes()
        try:
            stored = storage.upload_file(data, Path(args.put).name)
        except StorageError as exc:
            print(f"put 失败：{exc}")
            return 1
        print(f"put ok：{stored.key}  {stored.size_bytes}B")
        print(f"  签名地址（15 分钟）：{stored.url}")
        print(f"  永久公开址：{stored.public_url or '(未配 S3_PUBLIC_DOMAIN / 桶非公共读)'}")

    try:
        objs = storage.list_objects(20)
        print(f"list_objects ok，前 20 条里 {len(objs)} 个对象")
        for key, size in objs:
            print(f"  {key}  {size}B")
    except StorageError as exc:
        print(f"list_objects 失败：{exc}")
        return 1
    return 0


def _check_s3(storage, settings, args) -> int:
    client = storage._boto()  # 同一个 boto3 客户端，脚本只读不改
    bucket = settings.s3_bucket_name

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
        origins = args.origin or DEFAULT_ORIGINS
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="对象存储（S3 / 阿里云 OSS）连通性与权限体检")
    ap.add_argument("--create-bucket", action="store_true", help="桶不存在时创建")
    ap.add_argument("--set-cors", action="store_true", help="下发允许浏览器跨域读的 CORS")
    ap.add_argument("--origin", action="append", default=[], help="允许的来源，可重复")
    ap.add_argument(
        "--put",
        nargs="?",
        const="samples/live/resume-cn-strong.pdf",
        default="",
        help="上传一个文件做写入测试；不带值则用 samples/live/resume-cn-strong.pdf",
    )
    args = ap.parse_args(argv)

    settings = get_settings()
    storage = build_storage(settings)
    if storage is None:
        print("未配置对象存储：S3_ENDPOINT_URL / S3_ACCESS_KEY / S3_SECRET_KEY / S3_BUCKET_NAME 缺项")
        return 2

    provider = resolve_provider(settings)
    _print_header(settings, provider, storage)
    if isinstance(storage, OssStorageClient):
        return _check_oss(storage, settings, args)
    return _check_s3(storage, settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
