"""探查外部画布站点：截图 + DOM 结构 + 网络请求（反推数据模型）。

用法：uv run python scripts/probe_canvas.py <url> <outdir>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

_CHROME = (
    Path.home()
    / "Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64"
    / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)


def main(url: str, outdir: Path) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    calls: list[dict] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            executable_path=str(_CHROME),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        ctx = browser.new_context(
            viewport={"width": 1680, "height": 1050},
            device_scale_factor=1,
            locale="zh-CN",
        )
        page = ctx.new_page()

        def on_response(resp):  # type: ignore[no-untyped-def]
            try:
                ctype = resp.headers.get("content-type", "")
                if "json" not in ctype:
                    return
                body = resp.json()
                text = json.dumps(body, ensure_ascii=False)
                calls.append(
                    {
                        "url": resp.url,
                        "status": resp.status,
                        "size": len(text),
                        "preview": text[:1200],
                    }
                )
            except Exception:  # noqa: BLE001
                pass

        page.on("response", on_response)
        page.on("console", lambda m: None)

        print(f"打开 {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        # 有些画布需要交互后才触发渲染
        page.mouse.move(800, 500)
        page.wait_for_timeout(2500)

        page.screenshot(path=str(outdir / "canvas-full.png"), full_page=False)
        print("  ✓ canvas-full.png")

        # 可见文本
        text = page.evaluate("() => document.body.innerText")
        (outdir / "text.txt").write_text(text or "", encoding="utf-8")
        print(f"  可见文本 {len(text or '')} 字")

        # DOM 概况：找可能的画布/节点容器
        dom = page.evaluate(
            """() => {
              const out = {title: document.title, url: location.href, nodes: [], canvas: null, buttons: [], inputs: []};
              // 找 canvas 元素
              document.querySelectorAll('canvas').forEach((c, i) => {
                out.canvas = out.canvas || {count: 0};
                out.canvas.count = (out.canvas.count||0) + 1;
                out.canvas.w = c.width; out.canvas.h = c.height;
              });
              // 找 class 里带 node / node- 的元素
              const seen = new Set();
              document.querySelectorAll('[class*="node"], [class*="Node"]').forEach((el) => {
                const cls = (el.className && el.className.baseVal !== undefined) ? el.className.baseVal : el.className;
                if (typeof cls !== 'string') return;
                const key = cls.split(' ').filter(c => /node/i.test(c)).join(' ');
                if (!key || seen.has(key)) return;
                seen.add(key);
                const r = el.getBoundingClientRect();
                out.nodes.push({cls: key.slice(0,140), w: Math.round(r.width), h: Math.round(r.height), text: (el.innerText||'').slice(0,80)});
              });
              out.nodes = out.nodes.slice(0, 60);
              document.querySelectorAll('button, [role="button"], [class*="toolbar"] *').forEach((b) => {
                const t = (b.innerText||'').trim();
                if (t && t.length < 30 && !out.buttons.includes(t)) out.buttons.push(t);
              });
              out.buttons = out.buttons.slice(0, 80);
              document.querySelectorAll('input, textarea, [contenteditable="true"]').forEach((i) => {
                out.inputs.push({tag: i.tagName, ph: i.getAttribute('placeholder')||'', cls: String(i.className).slice(0,80)});
              });
              out.inputs = out.inputs.slice(0, 40);
              return out;
            }"""
        )
        (outdir / "dom.json").write_text(json.dumps(dom, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  ✓ dom.json（节点类 {len(dom.get('nodes') or [])} 条）")

        # 接口
        calls.sort(key=lambda x: -x["size"])
        (outdir / "calls.json").write_text(json.dumps(calls, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  ✓ calls.json（{len(calls)} 个 JSON 响应）")

        browser.close()

    print("\n=== 可见文本（前 1200 字）===")
    print((text or "")[:1200])
    print("\n=== 按钮 ===")
    print("、".join(dom.get("buttons") or [])[:800])
    print("\n=== 节点容器 ===")
    for n in (dom.get("nodes") or [])[:15]:
        print(f"  {n['w']}x{n['h']}  {n['cls'][:70]}  | {n['text'][:50]}")
    print("\n=== 最大的 JSON 响应 ===")
    for c in calls[:6]:
        print(f"  {c['size']:>7}B {c['status']} {c['url'][:110]}")
    return 0


if __name__ == "__main__":
    u = sys.argv[1] if len(sys.argv) > 1 else ""
    if not u:
        raise SystemExit("用法：python scripts/probe_canvas.py <url> <outdir>")
    sys.exit(main(u, Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/canvas-probe")))
