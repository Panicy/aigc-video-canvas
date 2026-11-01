"""P2 画布界面截图：空态、导入工程、节点参数、机位预设、版本面板。"""

from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5273"
API = "http://127.0.0.1:8000"
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"
TOONFLOW = Path("/Users/xilanli/项目/贵州拓肯/aigc/video1/画布1.json")

_CHROME = (
    Path.home()
    / "Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64"
    / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)


@contextmanager
def api_client():
    c = httpx.Client(base_url=API, timeout=60, trust_env=False)
    try:
        tok = c.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}
        ).json()["access_token"]
        c.headers["Authorization"] = f"Bearer {tok}"
        yield c
    finally:
        c.close()


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)

    with api_client() as c:
        projects = c.get("/api/v1/projects").json()["items"]
        project = next((p for p in projects if p["status"] == "locked"), projects[0])
        pid = project["id"]
        print(f"项目：{project['name']}")

        made: list[str] = []
        # 清掉旧画布，保证截图干净
        for cv in c.get(f"/api/v1/projects/{pid}/canvases").json()["items"]:
            c.delete(f"/api/v1/canvases/{cv['id']}")

        # 造两张：导入的 + 从分集铺开的
        raw = json.loads(TOONFLOW.read_text(encoding="utf-8"))
        imp = c.post(
            f"/api/v1/projects/{pid}/canvases/import",
            json={"doc": raw, "name": "ToonFlow 导入", "format": "auto"},
        ).json()
        made.append(imp["id"])

        eps = c.get(f"/api/v1/projects/{pid}/episodes-for-canvas").json()["items"]
        made_ep = None
        if eps:
            made_ep = c.post(
                f"/api/v1/projects/{pid}/canvases/from-episode", json={"episode_id": eps[0]["id"]}
            ).json()
            made.append(made_ep["id"])
            print(f"从分集铺开：{made_ep['node_count']} 节点")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=str(_CHROME), args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        ctx = browser.new_context(viewport={"width": 1680, "height": 1000})
        page = ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(BASE, wait_until="networkidle")
        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_timeout(1500)

        page.goto(f"{BASE}/projects/{pid}/canvas", wait_until="networkidle")
        page.wait_for_timeout(2500)
        page.screenshot(path=str(outdir / "60-canvas.png"))
        print("  ✓ 60-canvas.png")

        # 添加节点面板
        add = page.locator('button:has-text("+ 添加节点")')
        if add.count():
            add.click()
            page.wait_for_timeout(600)
            page.screenshot(path=str(outdir / "61-palette.png"))
            print("  ✓ 61-palette.png")
            # 加一个视频节点
            vb = page.locator('button:has-text("视频生成")').last
            if vb.count():
                vb.click()
                page.wait_for_timeout(1200)
                page.screenshot(path=str(outdir / "62-new-video.png"))
                print("  ✓ 62-new-video.png")

        # 机位预设
        cam = page.locator('[data-id^="video_"]').last.locator('button:has-text("🎬 机位")')
        if not cam.count():
            cam = page.locator('button:has-text("🎬 机位")').first
        if cam.count():
            cam.click(force=True)
            page.wait_for_timeout(700)
            page.screenshot(path=str(outdir / "63-camera-presets.png"))
            print("  ✓ 63-camera-presets.png")

        # 版本面板
        ver = page.locator('button:has-text("版本")').first
        if ver.count():
            ver.click()
            page.wait_for_timeout(900)
            page.screenshot(path=str(outdir / "64-versions.png"))
            print("  ✓ 64-versions.png")

        # 切到从分集铺开的画布
        if made_ep:
            page.goto(f"{BASE}/projects/{pid}/canvas", wait_until="networkidle")
            page.wait_for_timeout(1200)
            sel = page.locator("select").first
            opts = sel.locator("option")
            for i in range(opts.count()):
                if "第" in (opts.nth(i).inner_text() or ""):
                    sel.select_option(index=i)
                    page.wait_for_timeout(2200)
                    break
            page.screenshot(path=str(outdir / "65-from-episode.png"))
            print("  ✓ 65-from-episode.png")

        real = [e for e in errors if "favicon" not in e]
        print(f"  [控制台] {len(real)} 条错误")
        for e in real[:6]:
            print("   !", e[:200])
        browser.close()

    # 清理
    with api_client() as c:
        for cid in made:
            try:
                c.delete(f"/api/v1/canvases/{cid}")
            except Exception:  # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/aidrama_p2")))
