"""前端端到端：登录 → 新建项目 → 七道锁 → 提交锁定。

用法：uv run python scripts/ui_flow.py [outdir]
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

EMAIL = "admin@local.dev"
PASSWORD = "admin12345"
BASE = "http://127.0.0.1:5273"

_DEFAULT_CHROME = (
    Path.home()
    / "Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64"
    / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)


def _chrome_path() -> str | None:
    env = os.environ.get("AIDRAMA_CHROME")
    if env and Path(env).exists():
        return env
    return str(_DEFAULT_CHROME) if _DEFAULT_CHROME.exists() else None


def pick(page: Page, card_title: str, option: str) -> None:
    """在指定卡片里点某个选项。"""
    page.locator(f'section:has-text("{card_title}")').first.locator(
        f'button:has-text("{option}")'
    ).first.click()
    page.wait_for_timeout(150)


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%H%M%S")
    name = f"回魂验骨-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            executable_path=_chrome_path(),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_context(viewport={"width": 1440, "height": 1000}).new_page()

        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(BASE, wait_until="networkidle")
        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_selector("text=项目", timeout=15000)
        print("[1] 登录成功")

        page.click('button:has-text("新建项目")')
        page.wait_for_selector('input[placeholder="回魂验骨"]')
        page.fill('input[placeholder="回魂验骨"]', name)
        page.fill('input[placeholder="穿越短剧 · 40 集竖屏"]', "E2E 验证用例")
        page.screenshot(path=str(outdir / "10-new-project.png"))
        page.click('button:has-text("创建并配置锁")')
        page.wait_for_selector("text=七道前置锁", timeout=15000)
        print(f"[2] 已创建项目：{name}")

        page.screenshot(path=str(outdir / "11-locks-empty.png"), full_page=True)

        # 先选 A 锁（模型），多段判定才会生效、D 锁才会渲染出来
        pick(page, "模型版本", "② Seedance 2.0")
        page.wait_for_timeout(400)
        d_card = page.locator('section:has-text("段缝衔接")')
        has_d = d_card.count() > 0
        print(f"[3] 选 2.0 + 90s 后 D 锁出现: {has_d}")

        pick(page, "赛道分流", "① 国内剧")
        pick(page, "素材来源", "① 原创")
        pick(page, "画幅", "9:16 竖屏")
        pick(page, "交付形态", "③ 两者都交付")
        pick(page, "段缝衔接", "① 末帧定格承接")
        pick(page, "画风锁", "按你的推荐走")
        page.wait_for_timeout(300)
        page.screenshot(path=str(outdir / "12-locks-filled.png"), full_page=True)

        btn = page.locator('button:has-text("提交并锁定")')
        print(f"[4] 提交按钮可用: {btn.is_enabled()}")
        btn.click()
        page.wait_for_timeout(1500)

        status_text = page.locator("main").inner_text()[:400]
        locked = "已锁" in status_text
        print(f"[5] 提交后状态为已锁: {locked}")
        page.screenshot(path=str(outdir / "13-locks-done.png"), full_page=True)

        print("\n[控制台]")
        real = [e for e in errors if "favicon" not in e.lower() and "404" not in e]
        if real:
            for e in real[:8]:
                print("   ", e[:200])
        else:
            print("    无错误")

        browser.close()
    return 0 if locked else 1


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/aidrama_flow")
    raise SystemExit(main(target))
