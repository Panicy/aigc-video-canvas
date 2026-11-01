"""MCP 出图链路自测：完全模拟 WorkBuddy 连接器侧的调用序列。

用法：
    uv run python scripts/mcp_image_test.py <PAT>

模拟一个 Agent 会走的完整路径：
    list_projects → list_segments（找没图的镜头）→ run_image → get_task 轮询
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


def parse(result: Any) -> dict[str, Any]:
    text = result.content[0].text if result.content else ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


async def call(session: ClientSession, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return parse(await session.call_tool(name, args))


async def main(pat: str, url: str) -> int:
    http_client = create_mcp_http_client(headers={"Authorization": f"Bearer {pat}"}, timeout=None)
    async with streamable_http_client(url, http_client=http_client) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = [t.name for t in (await session.list_tools()).tools]
            print(f"[工具] {len(tools)} 个")
            for t in ("run_image", "get_task", "list_segments", "get_models", "list_assets"):
                print(f"   {'✓' if t in tools else '✗'} {t}")

            me = await call(session, "whoami", {})
            print(f"\n[whoami] {me.get('email')} · 可用 {me.get('available_points')} 点")

            projects = await call(session, "list_projects", {"limit": 5})
            project = next(
                (p for p in projects.get("items", []) if p["status"] == "locked"), None
            )
            if project is None:
                print("❌ 没有已锁项目")
                return 1
            print(f"[项目] {project['name']} ({project['id']})")

            episodes = await call(session, "list_episodes", {"project_id": project["id"]})
            if not episodes.get("items"):
                print("❌ 该项目没有分集")
                return 1
            ep_id = episodes["items"][0]["id"]
            print(f"[分集] 第 {episodes['items'][0]['episode_no']} 集 · {episodes['items'][0]['title']}")

            segs = await call(session, "list_segments", {"episode_id": ep_id})
            if not segs.get("ok"):
                print("❌ list_segments 失败：", segs)
                return 1
            print(
                f"[分镜] {segs['total_segments']} 段 / {segs['total_shots']} 镜 "
                f"/ 待出图 {segs['shots_without_image']} 镜"
            )

            models = await call(session, "get_models", {})
            usable = [m for m in models["image_models"] if m["provider"] == "mock"]
            model = usable[0]["model"]
            print(f"[模型] 本次用 {model}（{usable[0]['points']} 点/张）")

            pending = segs.get("pending_shots") or []
            target_kind, target_id = "project", project["id"]
            if pending:
                target_kind, target_id = "shot", pending[0]["shot_id"]
                print(f"[目标] 段 {pending[0]['segment_no']} 镜 {pending[0]['shot_no']} ({target_id})")

            submitted = await call(
                session,
                "run_image",
                {
                    "project_id": project["id"],
                    "prompt": "中景，斜角30-60°：林渊立于堂屋门槛，油灯左侧冷光，雨夜湿衣，写实电影质感",
                    "model": model,
                    "aspect_ratio": "9:16",
                    "target_kind": target_kind,
                    "target_id": target_id,
                },
            )
            if not submitted.get("ok"):
                print("❌ run_image 失败：")
                print(json.dumps(submitted, ensure_ascii=False, indent=2))
                return 1
            task_id = submitted["task"]["id"]
            print(f"\n[run_image] task={task_id} 状态={submitted['task']['status']} "
                  f"预占={submitted['task']['points_estimated']} 点")
            print(f"             余额 {submitted['balance']['available']} 可用 / "
                  f"{submitted['balance']['frozen']} 冻结")
            print(f"             下一步: {submitted['next_step']}")

            final = None
            for i in range(40):
                await asyncio.sleep(1.5)
                st = await call(session, "get_task", {"task_id": task_id})
                task = st["task"]
                print(f"  轮询 {i+1}: {task['status']} {task['progress']}%")
                if task["status"] in ("succeeded", "failed", "cancelled"):
                    final = st
                    break

            if not final or final["task"]["status"] != "succeeded":
                print("❌ 任务未成功")
                print(json.dumps(final, ensure_ascii=False, indent=2)[:800])
                return 1

            t = final["task"]
            print(f"\n[get_task] 成功")
            print(f"   asset_id : {t['asset_id']}")
            print(f"   图片地址 : {t['asset_url']}")
            print(f"   结算点数 : {t['points_settled']}")

            assets = await call(session, "list_assets", {"project_id": project["id"], "kind": "image"})
            print(f"\n[list_assets] 共 {assets['total']} 张图")

            gens = await call(session, "list_generations", {"project_id": project["id"], "limit": 3})
            print(f"[list_generations] 最近 {gens['total']} 条")

    print("\n✅ MCP 出图链路全通")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    endpoint = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000/mcp"
    raise SystemExit(asyncio.run(main(sys.argv[1], endpoint)))
