"""截图脚本：把改造后的 4 个核心界面存成 webp（README 用）。

用法：python scripts/capture_screenshots.py --url http://127.0.0.1:8502 --out docs/screenshots
依赖：playwright + 本机 Chrome（channel="chrome"，不额外下载浏览器）
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path

PAGES = [
    ("01-jobs.webp", "岗位管理"),
    ("02-talent.webp", "人才库"),
    ("03-match.webp", "智能匹配"),
    ("04-settings.webp", "设置"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8502")
    parser.add_argument("--out", default="docs/screenshots")
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=900)
    args = parser.parse_args()

    try:
        from PIL import Image
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 本地工具脚本
        print(f"缺少依赖：{exc}（pip install playwright pillow）")
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": args.width, "height": args.height}, device_scale_factor=2)
        page.goto(args.url, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(4000)
        for name, label in PAGES:
            if name != PAGES[0][0]:
                # Streamlit 在 rerun 期间的第一次点击可能被吞，最多重试 3 次
                for _attempt in range(3):
                    page.locator(
                        'section[data-testid="stSidebar"] label[data-testid="stRadioOption"]',
                        has_text=label,
                    ).first.click()
                    page.wait_for_timeout(2500)
                    on = page.eval_on_selector_all(
                        'section[data-testid="stSidebar"] div[data-selected="true"]',
                        "els => els.map(e => e.innerText)",
                    )
                    if on and label in on[0]:
                        break
                else:
                    raise RuntimeError(f"侧栏切换失败：{label}")
                page.wait_for_timeout(2000)
            raw = page.screenshot(full_page=False)
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            target = out_dir / name
            image.save(target, "WEBP", quality=82, method=6)
            print(f"{target} · {image.width}x{image.height} · {target.stat().st_size // 1024} KB")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
