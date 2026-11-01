"""导演台端到端截图：剧本 Tab + 分镜 Tab。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5273"
API = "http://127.0.0.1:8000"
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"

_CHROME = (
    Path.home()
    / "Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64"
    / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)


def find_target() -> tuple[str, str]:
    """找一个已锁且已有分集的项目。"""
    with httpx.Client(base_url=API, timeout=20) as c:
        token = c.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}
        ).json()["access_token"]
        c.headers["Authorization"] = f"Bearer {token}"
        for p in c.get("/api/v1/projects").json()["items"]:
            if p["status"] != "locked":
                continue
            eps = c.get(f"/api/v1/projects/{p['id']}/episodes").json()["items"]
            if eps:
                return p["id"], p["name"]
    raise SystemExit("没有找到符合条件的项目（需已锁且有分集）")


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    pid, name = find_target()
    print(f"目标项目：{name} ({pid})")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            executable_path=str(_CHROME) if _CHROME.exists() else None,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_context(viewport={"width": 1600, "height": 1000}).new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(BASE, wait_until="networkidle")
        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_timeout(1200)

        page.goto(f"{BASE}/projects/{pid}/director", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(outdir / "20-script.png"), full_page=True)
        print("[1] 剧本 Tab 已截图")

        page.click('button:has-text("分镜 · 机位")')
        page.wait_for_timeout(1500)
        page.screenshot(path=str(outdir / "21-storyboard.png"), full_page=True)
        print("[2] 分镜 Tab 已截图")

        # 展开七段式
        compile_btn = page.locator('button:has-text("编译七段式")')
        if compile_btn.count():
            compile_btn.first.click()
            page.wait_for_timeout(1500)
            page.screenshot(path=str(outdir / "22-compiled.png"), full_page=True)
            print("[3] 七段式编译已截图")

        real = [e for e in errors if "favicon" not in e.lower()]
        print("\n[控制台]", "无错误" if not real else real[:5])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/aidrama_p3")))
