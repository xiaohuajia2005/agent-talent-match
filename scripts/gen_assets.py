"""生成前端素材：调绘画模型出图 → 压成 webp → 落到 assets/img/。

设计目标（P5-视觉增强）：
- **离线**：素材在开发期生成并入库，运行时不调任何绘画 API；
- **可重放**：prompt 全部写死在本文件里，`--dry-run` 只打印不打网络；
- **不重复**：目标文件已存在就跳过，要重出加 `--force`；
- **降级**：任何失败都以结构化 JSON 报错退出，前端另有 CSS 兜底，不依赖本脚本成功。

用法：
    python scripts/gen_assets.py --dry-run
    python scripts/gen_assets.py                  # 生成缺失素材（需要 API Key）
    python scripts/gen_assets.py --compress-only  # 只把 assets/img/raw/*.png 压成 webp
    python scripts/gen_assets.py --only hero-bg   # 只做一张

需要环境变量（生成模式）：
    ATM_ASSET_API_KEY    绘画模型 API Key
    ATM_ASSET_API_BASE   默认 https://ark.cn-beijing.volces.com/api/v3
    ATM_ASSET_MODEL      默认 doubao-seedream-4-0-250828

输出约定：
- 成功：`{"ok": true, "results": [{"asset": ..., "status": "written|skipped", "path": ..., "bytes": ...}]}`
- 失败：`{"ok": false, "results": [...], "errors": [{"asset": ..., "code": ..., "message": ...}]}`

退出码：0 全部成功或跳过；1 有失败；2 参数错误。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = PROJECT_ROOT / "assets" / "img"
RAW_DIR = ASSET_DIR / "raw"
STEP_DIR = ASSET_DIR / "step-icons"

# 统一 prompt 前缀：所有出图共用，保证同一套视觉语言
PROMPT_PREFIX = (
    "flat vector illustration, academic institutional style, deep navy blue #0B3D91 "
    "with restrained crimson #C8102E accent, clean geometric, generous whitespace, "
    "no text, no letters, no watermark, no faces, no photorealism"
)
ICON_PREFIX = PROMPT_PREFIX + ", uniform linear icon set, consistent 2px stroke for linear icons"

MAX_BYTES = 200 * 1024  # webp 单张 < 200KB


@dataclass
class AssetSpec:
    name: str
    scene: str
    width: int = 1600
    height: int = 900
    kind: str = "illustration"  # illustration | icon
    note: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def filename(self) -> str:
        return f"{self.name}.webp"

    @property
    def prompt(self) -> str:
        prefix = ICON_PREFIX if self.kind == "icon" else PROMPT_PREFIX
        tail = (
            ", centered single icon, transparent background, 1:1 canvas"
            if self.kind == "icon"
            else ", wide banner composition, calm negative space on the left for overlaid headings"
        )
        return prefix + ", " + self.scene + tail


ASSETS: list[AssetSpec] = [
    AssetSpec(
        "hero-bg",
        "abstract academic library facade: fluted columns, arched windows and a flat stack of book spines, "
        "a faint dotted grid in the background",
        2000,
        760,
        note="每页 hero 的背景图，上叠 CSS 渐变与文字",
    ),
    AssetSpec(
        "empty-recall",
        "an empty archive shelf with a large magnifier hovering beside it, a few loose document cards",
        960,
        720,
        note="召回为空时的空态插画",
    ),
    AssetSpec(
        "empty-evidence",
        "a single document sheet with dashed citation lines and a broken link mark, one small warning triangle",
        960,
        720,
        note="证据缺失 / 未通过回查时的空态插画",
    ),
]

# ---------- 纯矢量素材：不调模型，直接写文件，保证离线可复现 ----------
VECTOR_ASSETS = {

    # 步骤条图标：模型出图实测风格不统一且带白底，改为同一套几何规则手绘 SVG
    **{
        f"step-icons/{name}.svg": (
            '<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 32 32" '
            'fill="none" stroke="#0B3D91" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            + body
            + "</svg>"
        )
        for name, body in {
            "upload": (
                '<rect x="9" y="3.5" width="14" height="10" rx="1.5"/>'
                '<path d="M16 13v10"/><path d="M12.5 16.5 16 13l3.5 3.5"/>'
                '<path d="M6 21v5.5h20V21"/>'
                '<circle cx="16" cy="23" r="1.4" fill="#C8102E" stroke="none"/>'
            ),
            "recall": (
                '<path d="M5 5.5h22l-8.5 10.5v8l-5 3.5V16L5 5.5Z"/>'
                '<path d="M11 2.5h10"/>'
                '<circle cx="16" cy="27" r="1.4" fill="#C8102E" stroke="none"/>'
            ),
            "judge": (
                '<path d="M16 5v21"/><path d="M9.5 27h13"/><path d="M5.5 11h21"/>'
                '<path d="M5.5 11 2.5 17.5h6L5.5 11Z"/><path d="M26.5 11l-3 6.5h6l-3-6.5Z"/>'
                '<circle cx="16" cy="6.5" r="1.4" fill="#C8102E" stroke="none"/>'
            ),
            "review": (
                '<path d="M16 3.5 26.5 8v7c0 6.2-4.3 10.3-10.5 13.2C9.8 25.3 5.5 21.2 5.5 15V8L16 3.5Z"/>'
                '<path d="M11 15.2l3.4 3.4 6.6-6.6"/>'
            ),
            "report": (
                '<rect x="6.5" y="3.5" width="19" height="25" rx="2"/>'
                '<path d="M10.5 9.5h11"/><path d="M10.5 13.5h6"/>'
                '<path d="M11.5 24v-3.5"/><path d="M16 24v-6.5"/>'
                '<path d="M20.5 24v-4.5" stroke="#C8102E"/>'
            ),
            "eval": (
                '<path d="M5.5 24a10.5 10.5 0 0 1 21 0"/>'
                '<path d="M16 24 21.5 18"/>'
                '<path d="M16 5.5v3"/><path d="M7.6 9.2l2.1 2.1"/><path d="M24.4 9.2l-2.1 2.1"/>'
                '<circle cx="16" cy="24" r="1.6" fill="#C8102E" stroke="none"/>'
            ),
        }.items()
    },
    # 分区标题左侧的小装饰：两条竖线 + 一个菱形
    "section-accent.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="28" viewBox="0 0 18 28" fill="none">'
        '<rect x="1" y="0" width="3" height="28" rx="1.5" fill="#0B3D91"/>'
        '<rect x="7" y="6" width="3" height="16" rx="1.5" fill="#C8102E"/>'
        '<path d="M15 14L11 10L15 6L19 10L15 14Z" fill="#0B3D91" opacity="0.18"/>'
        "</svg>"
    ),
    # 页面背景点阵
    "pattern-dots.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">'
        '<circle cx="2" cy="2" r="1" fill="#0B3D91" opacity="0.16"/>'
        "</svg>"
    ),
}


def log(message: str) -> None:
    print(message, file=sys.stderr)


def http_images(prompt: str, spec: AssetSpec, timeout: int = 180) -> bytes:
    """调一次绘画模型，返回图片字节。失败抛 RuntimeError（结构化 code 由调用方包装）。"""
    api_key = os.environ.get("ATM_ASSET_API_KEY", "").strip()
    if not api_key:
        raise LookupError("credentials_missing: 未设置 ATM_ASSET_API_KEY")
    base = os.environ.get("ATM_ASSET_API_BASE", "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
    model = os.environ.get("ATM_ASSET_MODEL", "doubao-seedream-4-0-250828")
    payload = {
        "model": model,
        "prompt": prompt,
        "size": f"{spec.width}x{spec.height}",
        "response_format": "b64_json",
        "watermark": False,
    }
    request = urllib.request.Request(
        f"{base}/images/generations",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # 4xx/5xx
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"http_{exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"network_error: {exc.reason}") from exc

    items = body.get("data") or []
    if not items:
        raise RuntimeError("empty_response: 响应里没有 data")
    first = items[0]
    if first.get("b64_json"):
        return base64.b64decode(first["b64_json"])
    if first.get("url"):
        with urllib.request.urlopen(first["url"], timeout=timeout) as response:
            return response.read()
    raise RuntimeError("empty_response: data[0] 既无 b64_json 也无 url")


def to_webp(source: Path, target: Path, max_bytes: int = MAX_BYTES) -> tuple[int, int]:
    """转 webp 并压到 max_bytes 以内：先降质量，再必要时降边长。返回 (bytes, quality)。"""
    from PIL import Image

    target.parent.mkdir(parents=True, exist_ok=True)
    image = Image.open(source)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")

    quality = 88
    scale = 1.0
    best = b""
    for _ in range(14):
        frame = image
        if scale < 1.0:
            frame = image.resize(
                (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                Image.LANCZOS,
            )
        buffer = __import__("io").BytesIO()
        frame.save(buffer, format="WEBP", quality=quality, method=6)
        best = buffer.getvalue()
        if len(best) <= max_bytes:
            break
        if quality > 62:
            quality -= 8
        else:
            scale *= 0.86
    target.write_bytes(best)
    return len(best), quality


def generate_one(spec: AssetSpec, *, force: bool, dry_run: bool) -> dict[str, Any]:
    target = (STEP_DIR if spec.kind == "icon" else ASSET_DIR) / spec.filename
    if dry_run:
        return {
            "asset": spec.name,
            "status": "dry-run",
            "target": str(target.relative_to(PROJECT_ROOT)),
            "size": f"{spec.width}x{spec.height}",
            "prompt": spec.prompt,
        }
    if target.exists() and not force:
        return {
            "asset": spec.name,
            "status": "skipped",
            "path": str(target.relative_to(PROJECT_ROOT)),
            "bytes": target.stat().st_size,
        }

    raw = RAW_DIR / f"{spec.name}.png"
    if not raw.exists():
        data = http_images(spec.prompt, spec)
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(data)
    size, quality = to_webp(raw, target, MAX_BYTES if spec.kind != "icon" else 48 * 1024)
    return {
        "asset": spec.name,
        "status": "written",
        "path": str(target.relative_to(PROJECT_ROOT)),
        "bytes": size,
        "quality": quality,
    }


def write_vectors(*, force: bool, dry_run: bool) -> list[dict[str, Any]]:
    results = []
    for filename, content in VECTOR_ASSETS.items():
        target = ASSET_DIR / filename
        if dry_run:
            results.append({"asset": filename, "status": "dry-run", "kind": "svg", "bytes": len(content)})
            continue
        if target.exists() and not force:
            results.append({"asset": filename, "status": "skipped", "path": str(target.relative_to(PROJECT_ROOT))})
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        results.append({"asset": filename, "status": "written", "path": str(target.relative_to(PROJECT_ROOT))})
    return results


# ---------- 纯离线派生：不调模型，从已落盘的 raw 图裁出报告用的横带 ----------
DERIVED_ASSETS: list[tuple[str, str, int, int]] = [
    # (源 raw 名, 目标 webp 名, 宽, 高)
    ("hero-bg", "hero-band", 1600, 480),
]


def derive_assets(*, force: bool, dry_run: bool) -> list[dict[str, Any]]:
    """把 raw 原图按目标比例中心裁切并压成 webp（报告横幅按 1600x480 使用）。

    与模型生成解耦：没有 API Key 也能重跑，保证报告里的横幅尺寸可复现。
    """
    results: list[dict[str, Any]] = []
    for source_name, target_name, width, height in DERIVED_ASSETS:
        source = RAW_DIR / f"{source_name}.png"
        target = ASSET_DIR / f"{target_name}.webp"
        if dry_run:
            results.append({"asset": target_name, "status": "dry-run", "kind": "derived",
                            "size": f"{width}x{height}", "source": str(source.relative_to(PROJECT_ROOT)),
                            "target": str(target.relative_to(PROJECT_ROOT))})
            continue
        if target.exists() and not force:
            results.append({"asset": target_name, "status": "skipped",
                            "path": str(target.relative_to(PROJECT_ROOT)), "bytes": target.stat().st_size})
            continue
        if not source.exists():
            results.append({"asset": target_name, "status": "missing_source",
                            "expected": str(source.relative_to(PROJECT_ROOT))})
            continue
        from PIL import Image

        image = Image.open(source).convert("RGB")
        ratio = max(width / image.width, height / image.height)
        frame = image.resize((round(image.width * ratio), round(image.height * ratio)), Image.LANCZOS)
        left = (frame.width - width) // 2
        top = (frame.height - height) // 2
        frame = frame.crop((left, top, left + width, top + height))
        tmp = target.with_suffix(".tmp.png")
        frame.save(tmp, format="PNG")
        size, quality = to_webp(tmp, target, MAX_BYTES)
        tmp.unlink(missing_ok=True)
        results.append({"asset": target_name, "status": "written", "bytes": size, "quality": quality,
                        "size": f"{width}x{height}", "path": str(target.relative_to(PROJECT_ROOT))})
    return results


def compress_only() -> int:
    """把 assets/img/raw/*.png 压成 webp（模型出图与压缩解耦，方便换模型）。"""
    results = []
    errors = []
    raws = sorted(RAW_DIR.glob("*.png")) if RAW_DIR.exists() else []
    if not raws:
        print(json.dumps({"ok": False, "errors": [{"code": "raw_missing", "message": "assets/img/raw 下没有 png"}]}, ensure_ascii=False))
        return 1
    for raw in raws:
        spec = next((item for item in ASSETS if item.name == raw.stem), None)
        target = (STEP_DIR if spec and spec.kind == "icon" else ASSET_DIR) / f"{raw.stem}.webp"
        try:
            size, quality = to_webp(raw, target, MAX_BYTES if not spec or spec.kind != "icon" else 48 * 1024)
            results.append({"asset": raw.stem, "status": "written", "bytes": size, "quality": quality,
                            "path": str(target.relative_to(PROJECT_ROOT))})
        except Exception as exc:  # noqa: BLE001 - 结构化回报
            errors.append({"asset": raw.stem, "code": "compress_failed", "message": str(exc)})
    print(json.dumps({"ok": not errors, "results": results, "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 P5 前端素材（离线、可重放）")
    parser.add_argument("--dry-run", action="store_true", help="只打印 prompt 与目标路径，不打网络")
    parser.add_argument("--force", action="store_true", help="已存在的素材也重新生成")
    parser.add_argument("--only", default="", help="只处理指定素材名（逗号分隔）")
    parser.add_argument("--compress-only", action="store_true", help="只压缩 assets/img/raw/*.png")
    parser.add_argument("--derive", action="store_true", help="只从 raw 派生固定尺寸素材（如 1600x480 报告横幅）")
    parser.add_argument("--retries", type=int, default=3, help="单张失败重试次数")
    args = parser.parse_args(argv)

    if args.compress_only:
        return compress_only()

    if args.derive:
        derived = derive_assets(force=args.force, dry_run=args.dry_run)
        ok = all(item["status"] in ("written", "skipped", "dry-run") for item in derived)
        print(json.dumps({"ok": ok, "results": derived}, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    wanted = {item.strip() for item in args.only.split(",") if item.strip()}
    targets = [spec for spec in ASSETS if not wanted or spec.name in wanted]
    if wanted and not targets:
        print(json.dumps({"ok": False, "errors": [{"code": "unknown_asset", "message": f"未知素材：{sorted(wanted)}"}]}, ensure_ascii=False))
        return 2

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    results.extend(write_vectors(force=args.force, dry_run=args.dry_run))

    for spec in targets:
        attempt = 0
        while True:
            attempt += 1
            try:
                results.append(generate_one(spec, force=args.force, dry_run=args.dry_run))
                break
            except LookupError as exc:  # 没配 Key：不重试
                errors.append({"asset": spec.name, "code": "credentials_missing", "message": str(exc)})
                break
            except RuntimeError as exc:
                if attempt >= max(1, args.retries):
                    errors.append({"asset": spec.name, "code": "generate_failed", "message": str(exc),
                                   "attempts": attempt})
                    break
                wait = 1.5 ** attempt
                log(f"[retry] {spec.name} 第 {attempt} 次失败：{exc}；{wait:.1f}s 后重试")
                time.sleep(wait)

    payload = {"ok": not errors, "results": results, "errors": errors}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if errors:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
