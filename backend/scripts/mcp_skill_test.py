"""MCP 技能工具链路自测：list_skills / read_skill_file / search_skill / bind_skill。

用法：uv run python scripts/mcp_skill_test.py <PAT>
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

URL = "http://127.0.0.1:8000/mcp"
API = "http://127.0.0.1:8000"
PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: Any = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ✅ {name}" + (f" · {detail}" if detail != "" else ""))
    else:
        FAIL += 1
        print(f"  ❌ {name}" + (f" · {detail}" if detail != "" else ""))


async def call(session: ClientSession, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await session.call_tool(name, args)
    text = result.content[0].text if result.content else "{}"
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


def project_id() -> str:
    """取项目用账号登录 —— REST 接口认 JWT，不认 PAT（PAT 只给 MCP 用）。"""
    with httpx.Client(base_url=API, timeout=20, trust_env=False) as c:
        tok = c.post(
            "/api/v1/auth/login", json={"email": "admin@local.dev", "password": "admin12345"}
        ).json()["access_token"]
        c.headers["Authorization"] = f"Bearer {tok}"
        for p in c.get("/api/v1/projects").json()["items"]:
            if p["status"] == "locked":
                return str(p["id"])
    raise SystemExit("没有已锁项目")


async def run(pat: str, pid: str) -> None:
    http_client = create_mcp_http_client(headers={"Authorization": f"Bearer {pat}"}, timeout=None)
    async with streamable_http_client(URL, http_client=http_client) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            print("[0] 工具清单")
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            wanted = ("list_skills", "read_skill_file", "search_skill", "bind_skill")
            check("技能工具已注册", all(n in names for n in wanted), f"{len(names)} 个工具")

            print("\n[1] list_skills")
            r = await call(session, "list_skills", {"project_id": pid})
            items = r.get("items") or []
            check("列出已装技能", len(items) >= 1, [i["name"] for i in items])
            sdd = next((i for i in items if i["name"] == "short-drama-director"), None)
            check(
                "标记了项目绑定状态",
                sdd is not None and sdd.get("bound_to_project") is True,
                (sdd or {}).get("bound_to_project"),
            )
            check(
                "返回参考数而不是正文",
                sdd is not None and (sdd.get("references") or 0) >= 40,
                (sdd or {}).get("references"),
            )

            print("\n[2] read_skill_file 按章节")
            r = await call(
                session,
                "read_skill_file",
                {"project_id": pid, "skill": "short-drama-director", "section": "使用入口"},
            )
            check("命中章节", r.get("kind") == "section", r.get("title"))
            check("返回正文", len(r.get("content") or "") > 200, f"{r.get('chars')} 字")

            print("\n[3] read_skill_file 错误引导")
            r = await call(
                session,
                "read_skill_file",
                {"project_id": pid, "skill": "short-drama-director", "section": "camera-specs"},
            )
            hint = str((r.get("error") or {}).get("hint") or "")
            check("误当章节名时给出可执行 hint", "path='references/" in hint, hint[:70])

            print("\n[4] search_skill")
            r = await call(
                session,
                "search_skill",
                {"project_id": pid, "skill": "short-drama-director", "keyword": "段缝"},
            )
            check("有命中", (r.get("hits") or 0) > 0, f"{r.get('hits')} 处")
            check("命中带出处", all("where" in x for x in (r.get("items") or [])[:3]))

            print("\n[5] bind_skill 幂等")
            r1 = await call(
                session, "bind_skill", {"project_id": pid, "skill_name": "short-drama-director"}
            )
            r2 = await call(
                session, "bind_skill", {"project_id": pid, "skill_name": "short-drama-director"}
            )
            check("重复绑定不报错", r1.get("ok") is not False and r2.get("ok") is not False)
            bound = r2.get("bound") or []
            check("绑定列表不重复", len(bound) == len(set(bound)), bound)

            print("\n[6] 未绑定技能的错误")
            r = await call(
                session, "read_skill_file", {"project_id": pid, "skill": "不存在的技能"}
            )
            err = r.get("error") or {}
            check("提示未绑定并给下一步", err.get("code") == "skill_not_bound", err.get("message"))


async def main(pat: str) -> int:
    pid = project_id()
    print(f"项目：{pid}\n")
    await run(pat, pid)
    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} · 失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    pat_arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if not pat_arg:
        raise SystemExit("用法：python scripts/mcp_skill_test.py <PAT>")
    sys.exit(asyncio.run(main(pat_arg)))
