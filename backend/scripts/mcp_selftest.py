"""MCP 链路自测：模拟 WorkBuddy 连接器，用 PAT 调工具。

用法：
    uv run python scripts/mcp_selftest.py <PAT> [http://127.0.0.1:8000/mcp]
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


async def main(pat: str, url: str) -> int:
    http_client = create_mcp_http_client(
        headers={"Authorization": f"Bearer {pat}"}, timeout=None
    )
    async with streamable_http_client(url, http_client=http_client) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            print(f"[工具] {len(names)} 个: {names}")

            for name, args in (
                ("whoami", {}),
                ("list_projects", {"limit": 5}),
                ("get_camera_enums", {}),
            ):
                result = await session.call_tool(name, args)
                text = result.content[0].text if result.content else ""
                payload = json.loads(text) if text.startswith("{") else text
                print(f"\n[{name}]")
                print(json.dumps(payload, ensure_ascii=False, indent=2)[:600])

    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    pat_arg = sys.argv[1]
    endpoint = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000/mcp"
    raise SystemExit(asyncio.run(main(pat_arg, endpoint)))
