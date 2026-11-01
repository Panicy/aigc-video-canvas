"""前端端到端截图：登录 → 项目列表。

用法：uv run python scripts/ui_shot.py [outdir]
复用 ms-playwright 缓存的 Chromium，避免重复下载。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

EMAIL = "admin@local.dev"
PASSWORD = "admin12345"
BASE = "http://127.0.0.1:5273"

_DEFAULT_CHROME = (
    Path.home()
    / "Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64"
    / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)


def _chrome_path() -> str | None:
    """复用本机已缓存的 Chrome for Testing，避免重新下载上百 MB。"""
    env = os.environ.get("AIDRAMA_CHROME")
    if env and Path(env).exists():
        return env
    if _DEFAULT_CHROME.exists():
        return str(_DEFAULT_CHROME)
    return None  # 回退到 playwright 自带浏览器


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            executable_path=_chrome_path(),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()

        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(BASE, wait_until="networkidle")
        page.screenshot(path=str(outdir / "01-login.png"))
        print("[1] 登录页已截图")

        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_timeout(1800)
        page.screenshot(path=str(outdir / "02-projects.png"))
        print("[2] 登录后已截图")

        heading = page.locator("h1").first.inner_text()
        print(f"    页面标题: {heading}")
        cards = page.locator("article").count()
        print(f"    项目卡片数: {cards}")

        if errors:
            print("\n[控制台错误]")
            for e in errors[:10]:
                print("   ", e[:200])
        else:
            print("\n[控制台] 无错误")

        browser.close()
    return 0


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/aidrama_shots")
    raise SystemExit(main(target))
