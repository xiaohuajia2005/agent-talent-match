"""截图脚本：把 V2 蓝灰版的核心界面存成 webp（README 用）。

用法：python scripts/capture_screenshots.py --url http://127.0.0.1:8502 --out docs/screenshots
依赖：playwright + 本机 Chrome（channel="chrome"，不额外下载浏览器）

导航方式：侧栏是带 title 的 <a> 菜单（整页跳转），二级页靠卡片里的按钮进入，
所以这里按「链接文字」和「按钮文字」两种动作分别驱动。
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path

# (文件名, 动作, 目标)：nav=点侧栏链接，click=点页面按钮
PAGES = [
    ("01-jobs.webp", "nav", "岗位管理"),
    ("02-job-detail.webp", "click", "查看 JD 详情"),
    ("03-talent.webp", "nav", "人才库"),
    ("04-talent-detail.webp", "click", "详情"),
    ("05-match.webp", "nav", "匹配中心"),
    ("06-settings.webp", "nav", "评测与设置"),
]


def _open_detail(page, label: str, attempts: int = 5) -> None:
    """点卡片里的按钮进二级页；Streamlit 会吞掉 rerun 期间的首击，所以点完要轮询等「← 返回」。"""
    for _ in range(attempts):
        locator = page.get_by_role("button", name=label)
        if locator.count():
            try:
                locator.first.click(timeout=8000)
            except Exception:  # noqa: BLE001 - 元素被重绘打断就重来
                page.wait_for_timeout(1200)
                continue
        for _tick in range(16):
            if page.locator("button:has-text('← 返回')").count():
                return
            page.wait_for_timeout(500)
    raise RuntimeError(f"按钮点击失败：{label}")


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

        for name, action, target in PAGES:
            if action == "nav":
                page.locator('section[data-testid="stSidebar"] button', has_text=target).first.click()
                page.wait_for_timeout(3000)
            elif action == "click":
                _open_detail(page, target)
            else:
                raise RuntimeError(f"未知动作：{action}")

            # 先把鼠标移开，避免侧栏悬停气泡遮住菜单项再截图
            page.mouse.move(args.width - 60, args.height - 60)
            page.wait_for_timeout(700)
            raw = page.screenshot(full_page=False)
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            target_path = out_dir / name
            image.save(target_path, "WEBP", quality=82, method=6)
            print(f"{target_path} · {image.width}x{image.height} · {target_path.stat().st_size // 1024} KB")

        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
