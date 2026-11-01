"""P6 界面截图：技能管理 tab、项目技能绑定、Agent 对话（含流式与工具卡）。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5273"
API = "http://127.0.0.1:8000"
MOCK_PORT = 8766
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"
BACKEND = Path(__file__).resolve().parent.parent

_CHROME = (
    Path.home()
    / "Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64"
    / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)


def find_target() -> tuple[str, str]:
    with httpx.Client(base_url=API, timeout=20) as c:
        token = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
            "access_token"
        ]
        c.headers["Authorization"] = f"Bearer {token}"
        for p in c.get("/api/v1/projects").json()["items"]:
            if p["status"] == "locked":
                return p["id"], p["name"]
    raise SystemExit("没有已锁定的项目")


def main(outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    pid, name = find_target()
    print(f"目标项目：{name} ({pid})")

    mock = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "scripts.mock_llm:app", "--port", str(MOCK_PORT), "--log-level", "error"],
        cwd=str(BACKEND),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    old_base = ""
    try:
        for _ in range(30):
            try:
                if (
                    httpx.get(
                        f"http://127.0.0.1:{MOCK_PORT}/healthz", timeout=1, trust_env=False
                    ).status_code
                    == 200
                ):
                    break
            except httpx.HTTPError:
                time.sleep(0.3)

        with httpx.Client(base_url=API, timeout=30, trust_env=False) as c:
            token = c.post(
                "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}
            ).json()["access_token"]
            c.headers["Authorization"] = f"Bearer {token}"
            ds = next(
                p
                for p in c.get("/api/v1/admin/providers").json()["items"]
                if p["provider"] == "deepseek"
            )
            old_base = ds["base_url"]
            c.put(
                "/api/v1/admin/providers/deepseek",
                json={"api_key": "sk-mock-ui", "base_url": f"http://127.0.0.1:{MOCK_PORT}"},
            )

        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True, executable_path=str(_CHROME), args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
            ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

            page.goto(BASE, wait_until="networkidle")
            page.fill('input[type="email"]', EMAIL)
            page.fill('input[type="password"]', PASSWORD)
            page.click('button[type="submit"]')
            page.wait_for_timeout(1200)

            # 1) 管理后台 → 技能
            page.goto(f"{BASE}/admin", wait_until="networkidle")
            page.wait_for_timeout(600)
            page.click('button:has-text("技能")')
            page.wait_for_timeout(1000)
            page.screenshot(path=str(outdir / "50-skills.png"), full_page=False)
            print("  ✓ 50-skills.png")

            # 展开文件树
            btn = page.locator('button:has-text("文件树")').first
            if btn.count():
                btn.click()
                page.wait_for_timeout(800)
                page.screenshot(path=str(outdir / "51-skill-files.png"))
                print("  ✓ 51-skill-files.png")

            # 2) 项目详情 → 技能绑定
            page.goto(f"{BASE}/projects/{pid}", wait_until="networkidle")
            page.wait_for_timeout(900)
            page.mouse.wheel(0, 1400)
            page.wait_for_timeout(500)
            page.screenshot(path=str(outdir / "52-project-skills.png"))
            print("  ✓ 52-project-skills.png")

            # 3) Agent 页
            page.goto(f"{BASE}/projects/{pid}/agent", wait_until="networkidle")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(outdir / "53-agent-empty.png"))
            print("  ✓ 53-agent-empty.png")

            # 发消息，抓流式过程中的工具卡
            ta = page.locator("textarea")
            if ta.count():
                ta.fill("把第 1 集剧本写进平台，然后切成分镜")
                page.click('button:has-text("发送")')
                page.wait_for_timeout(2500)
                page.screenshot(path=str(outdir / "54-agent-running.png"))
                print("  ✓ 54-agent-running.png")
                page.wait_for_timeout(6000)
                page.screenshot(path=str(outdir / "55-agent-done.png"))
                print("  ✓ 55-agent-done.png")

                # 上下文装配弹层
                link = page.locator('button:has-text("看上下文装配")')
                if link.count():
                    link.click()
                    page.wait_for_timeout(900)
                    page.screenshot(path=str(outdir / "56-context.png"))
                    print("  ✓ 56-context.png")

            real = [e for e in errors if "favicon" not in e]
            print(f"  [控制台] {len(real)} 条错误")
            for e in real[:5]:
                print("   !", e[:160])
            browser.close()

    finally:
        mock.terminate()
        try:
            mock.wait(timeout=5)
        except subprocess.TimeoutExpired:
            mock.kill()
        with httpx.Client(base_url=API, timeout=20, trust_env=False) as c:
            token = c.post(
                "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}
            ).json()["access_token"]
            c.headers["Authorization"] = f"Bearer {token}"
            c.put("/api/v1/admin/providers/deepseek", json={"api_key": "", "base_url": old_base})
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/aidrama_p6")))
