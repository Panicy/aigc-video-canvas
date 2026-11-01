"""P4 界面截图：分镜出图 + 资产库。"""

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


def find_target() -> tuple[str, str]:
    with httpx.Client(base_url=API, timeout=20, trust_env=False) as c:
        token = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
            "access_token"
        ]
        c.headers["Authorization"] = f"Bearer {token}"
        for p in c.get("/api/v1/projects").json()["items"]:
            if p["status"] != "locked":
                continue
            eps = c.get(f"/api/v1/projects/{p['id']}/episodes").json()["items"]
            if eps:
                return p["id"], p["name"]
    raise SystemExit("找不到合适的项目")


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    pid, name = find_target()
    print(f"项目: {name} ({pid})")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=str(_CHROME), args=["--no-sandbox"]
        )
        ctx = browser.new_context(viewport={"width": 1600, "height": 1080})
        page = ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        # 登录
        page.goto(BASE, wait_until="networkidle")
        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_timeout(1200)

        # 导演台 → 分镜
        page.goto(f"{BASE}/projects/{pid}/director", wait_until="networkidle")
        page.click('button:has-text("分镜 · 机位")')
        page.wait_for_timeout(1800)
        page.screenshot(path=str(outdir / "30-storyboard-before.png"), full_page=True)
        print("[1] 分镜台首屏")

        # 点第一个待出图的镜头
        cells = page.locator('[data-testid="gen-cell"]')
        count = cells.count()
        print(f"[2] 待出图格数: {count}")
        if count > 0:
            cells.first.click()
            page.wait_for_timeout(2500)
            page.screenshot(path=str(outdir / "31-generating.png"), full_page=True)
            print("[3] 提交后（应有转圈）")

            # 等出图
            for i in range(30):
                page.wait_for_timeout(1500)
                if cells.count() < count:
                    break
            page.wait_for_timeout(1200)
            page.screenshot(path=str(outdir / "32-done.png"), full_page=True)
            print("[4] 出图完成")

            # 点缩略图看大图
            thumb = page.locator("button:has(img[alt='分镜图'])").first
            if thumb.count() > 0:
                thumb.click()
                page.wait_for_timeout(900)
                page.screenshot(path=str(outdir / "33-lightbox.png"))
                print("[5] 大图预览")
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)

        # 资产库
        page.goto(f"{BASE}/projects/{pid}/assets", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(outdir / "34-assets.png"), full_page=True)
        print("[6] 资产库")

        cards = page.locator("main .card.group")
        if cards.count() > 0:
            cards.first.click()
            page.wait_for_timeout(900)
            page.screenshot(path=str(outdir / "35-asset-preview.png"))
            print("[7] 资产预览")

        if errors:
            print("[控制台错误]")
            for e in errors[:6]:
                print("   ", e[:160])
        else:
            print("[控制台] 无错误")

        ctx.close()
        browser.close()
    return 0


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/aidrama_p4")
    raise SystemExit(main(out))
