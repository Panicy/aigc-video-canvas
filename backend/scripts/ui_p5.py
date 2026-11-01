"""P5 界面截图：管理后台三 tab + 段成片区块。"""

from __future__ import annotations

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


def find_project() -> str:
    with httpx.Client(base_url=API, timeout=20, trust_env=False) as c:
        token = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
            "access_token"
        ]
        c.headers["Authorization"] = f"Bearer {token}"
        for p in c.get("/api/v1/projects").json()["items"]:
            if p["status"] == "locked":
                return p["id"]
    raise SystemExit("没有已锁项目")


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    pid = find_project()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=str(_CHROME), args=["--no-sandbox"]
        )
        ctx = browser.new_context(viewport={"width": 1500, "height": 1000})
        page = ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(BASE, wait_until="networkidle")
        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_timeout(1200)

        # 管理后台
        page.goto(f"{BASE}/admin", wait_until="networkidle")
        page.wait_for_timeout(900)
        page.screenshot(path=str(outdir / "40-admin-providers.png"), full_page=True)
        print("[1] 管理后台 · 供应商")

        page.click('button:has-text("用户与充值")')
        page.wait_for_timeout(800)
        page.screenshot(path=str(outdir / "41-admin-users.png"), full_page=True)
        print("[2] 管理后台 · 用户")

        page.click('button:has-text("价目表")')
        page.wait_for_timeout(800)
        page.screenshot(path=str(outdir / "42-admin-prices.png"), full_page=True)
        print("[3] 管理后台 · 价目")

        # 段成片
        page.goto(f"{BASE}/projects/{pid}/director", wait_until="networkidle")
        page.click('button:has-text("分镜 · 机位")')
        page.wait_for_timeout(1800)
        # 展开段成片参数
        block = page.locator('button:has-text("生成视频")').first
        if block.count() > 0:
            block.click()
            page.wait_for_timeout(700)
            page.screenshot(path=str(outdir / "43-segment-video.png"), full_page=True)
            print("[4] 段成片参数面板")
        else:
            page.screenshot(path=str(outdir / "43-segment-video.png"), full_page=True)
            print("[4] 段成片（未找到按钮，已截整页）")

        if errors:
            print("[控制台错误]")
            for e in errors[:5]:
                print("   ", e[:150])
        else:
            print("[控制台] 无错误")

        ctx.close()
        browser.close()
    return 0


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/aidrama_p5")
    raise SystemExit(main(out))
