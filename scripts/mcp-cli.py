#!/usr/bin/env python3
"""MCP 命令行：直接驱动平台，不依赖任何客户端。

用途：没有 WorkBuddy Trust、或者想在 shell / CI 里跑的时候，用它代替点按钮。
凭据从 ~/.workbuddy/mcp.json 的 mcpServers.aidrama 读（也可以给 AIDRAMA_PAT）。

    python3 scripts/mcp-cli.py list                       # 看有哪些工具
    python3 scripts/mcp-cli.py call whoami
    python3 scripts/mcp-cli.py call get_canvas '{"canvas_id":"..."}'
    python3 scripts/mcp-cli.py call apply_canvas_ops '{"canvas_id":"...","ops":[...]}'

刻意用 http.client 而不是 requests/httpx：这两个都会读 HTTP_PROXY，
开发机上一旦配了代理，连 127.0.0.1 也会被劫持成 502。
"""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import sys
from urllib.parse import urlparse

DEFAULT_URL = "http://127.0.0.1:8000/mcp"
CONFIG = pathlib.Path.home() / ".workbuddy" / "mcp.json"
PROTOCOL = "2025-03-26"


def load_server() -> tuple[str, str]:
    """返回 (url, token)。token 优先级：环境变量 > mcp.json。"""
    url = DEFAULT_URL
    token = os.environ.get("AIDRAMA_PAT", "").strip()
    try:
        cfg = json.loads(CONFIG.read_text())
        entry = (cfg.get("mcpServers") or {}).get("aidrama") or {}
        url = str(entry.get("url") or url)
        auth = str((entry.get("headers") or {}).get("Authorization") or "")
        if not token and auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    if not token:
        sys.exit("找不到访问令牌：配 ~/.workbuddy/mcp.json 或设 AIDRAMA_PAT")
    return url, token


class Client:
    def __init__(self, url: str, token: str) -> None:
        u = urlparse(url)
        self.host = u.hostname or "127.0.0.1"
        self.port = u.port or (443 if u.scheme == "https" else 80)
        self.path = u.path or "/mcp"
        self.https = u.scheme == "https"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Connection": "close",
        }
        self.session = ""

    def _post(self, payload: dict) -> dict:
        conn = (
            http.client.HTTPSConnection(self.host, self.port, timeout=120)
            if self.https
            else http.client.HTTPConnection(self.host, self.port, timeout=120)
        )
        conn.request("POST", self.path, body=json.dumps(payload, ensure_ascii=False).encode(), headers=self.headers)
        resp = conn.getresponse()
        sid = resp.getheader("mcp-session-id")
        raw = resp.read().decode()
        conn.close()
        if sid:
            self.session = sid
        # streamable-http 回的是 SSE，取第一条 data
        for line in raw.split("\n"):
            if line.startswith("data:"):
                return json.loads(line[5:])
        return json.loads(raw) if raw.strip() else {}

    def connect(self) -> None:
        self._post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "aidrama-cli", "version": "1"},
                },
            }
        )
        self.headers["Mcp-Session-Id"] = self.session
        self.headers["MCP-Protocol-Version"] = PROTOCOL
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def list_tools(self) -> list[dict]:
        return (self._post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).get("result") or {}).get("tools") or []

    def call(self, name: str, args: dict) -> dict:
        out = self._post(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": name, "arguments": args}}
        )
        if "error" in out:
            return {"ok": False, "error": out["error"]}
        res = out.get("result") or {}
        text = (res.get("content") or [{}])[0].get("text", "")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"ok": not res.get("isError"), "text": text}


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    url, token = load_server()
    cli = Client(url, token)
    cli.connect()

    if cmd == "list":
        for t in cli.list_tools():
            desc = (t.get("description") or "").strip().split("\n")[0][:60]
            print(f"{t['name']:<24}{desc}")
        return

    if cmd == "call":
        if len(sys.argv) < 3:
            sys.exit("用法: mcp-cli.py call <tool> '<json args>'")
        args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        print(json.dumps(cli.call(sys.argv[2], args), ensure_ascii=False, indent=1))
        return

    sys.exit(f"未知命令 {cmd}（支持 list / call）")


if __name__ == "__main__":
    main()
