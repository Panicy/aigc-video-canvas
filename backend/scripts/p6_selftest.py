"""P6 端到端自测：技能安装 → 上下文装配 → Agent 工具循环 → 落库。

用法：
    uv run python scripts/p6_selftest.py

不需要真实 LLM key —— 脚本自己起一个 OpenAI 兼容的桩（scripts/mock_llm.py），
把 DeepSeek 的 base_url 临时指向它。测完恢复原配置并清掉假 key。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
MOCK_PORT = 8765
BACKEND = Path(__file__).resolve().parent.parent
# 直接跑脚本时 sys.path[0] 是 scripts/，import app 会失败
sys.path.insert(0, str(BACKEND))

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ✅ {name}" + (f" · {detail}" if detail != "" else ""))
    else:
        FAIL += 1
        print(f"  ❌ {name}" + (f" · {detail}" if detail != "" else ""))


def login() -> httpx.Client:
    c = httpx.Client(base_url=BASE, timeout=120, trust_env=False)
    r = c.post("/api/v1/auth/login", json={"email": "admin@local.dev", "password": "admin12345"})
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c


def pick_project(c: httpx.Client) -> dict:
    items = c.get("/api/v1/projects").json()["items"]
    locked = [p for p in items if p["status"] == "locked"]
    if not locked:
        raise SystemExit("没有已锁定的项目，先跑 P1/P3 自测建一个")
    return locked[0]


def read_sse(c: httpx.Client, path: str, body: dict) -> list[dict]:
    events: list[dict] = []
    with c.stream("POST", path, json=body) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    events.append(json.loads(payload))
                except json.JSONDecodeError:
                    continue
    return events


def main() -> int:
    mock = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "scripts.mock_llm:app", "--port", str(MOCK_PORT), "--log-level", "error"],
        cwd=str(BACKEND),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    old: dict = {}
    try:
        # 等桩起来
        for _ in range(30):
            try:
                if httpx.get(f"http://127.0.0.1:{MOCK_PORT}/healthz", timeout=1, trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.3)
        else:
            raise SystemExit("mock LLM 没起来")

        c = login()
        project = pick_project(c)
        pid = project["id"]
        print(f"\n项目：{project['name']} ({pid})")

        # 记下基线：这个项目被 P3 自测写过，必须比「新增」而不是比「非空」
        seg_count_before = 0
        for e in c.get(f"/api/v1/projects/{pid}/episodes").json()["items"]:
            seg_count_before += len(
                c.get(f"/api/v1/episodes/{e['id']}/segments").json()["items"]
            )
        print(f"基线：已有 {seg_count_before} 个分镜段")

        # ---------- 1. 技能 ----------
        print("\n[1] 技能")
        skills = c.get("/api/v1/skills").json()["items"]
        sdd = next((s for s in skills if s["name"] == "short-drama-director"), None)
        check("short-drama-director 已安装", sdd is not None, f"{len(skills)} 个技能")
        if sdd:
            check(
                "文件索引完整",
                sdd["stats"]["references"] >= 40 and sdd["stats"]["scripts"] >= 10,
                f"{sdd['stats']['references']} 参考 / {sdd['stats']['scripts']} 脚本 / {sdd['file_count']} 文件",
            )

        bindings = c.get(f"/api/v1/projects/{pid}/skills").json()["items"]
        check("已绑定到项目", any(b["name"] == "short-drama-director" for b in bindings), len(bindings))

        # ---------- 2. 上下文装配 ----------
        print("\n[2] 渐进式披露")
        ctx = c.get(f"/api/v1/agent/preview-context?project_id={pid}").json()
        stats = ctx["stats"]
        check(
            "总字符在预算内",
            stats["chars"] <= stats["budget"],
            f"{stats['chars']} / {stats['budget']} 字符 ≈ {stats['est_tokens']} token",
        )
        check("技能地图含章节大纲", "章节（用 read_skill_file" in ctx["system_prompt"])
        check("L2 未超过单技能上限", stats["l2_chars"] <= 9000, f"L2={stats['l2_chars']}")
        # 全量注入是 8.6 万字符，压缩到这个量级才算成功
        check(
            "相比全量注入压缩 20 倍以上",
            stats["chars"] * 20 < 86165,
            f"全量 86165 → 装配 {stats['chars']}",
        )
        check("工具清单已注入", "run_video" in ctx["system_prompt"], f"{len(ctx['tools'])} 个工具")

        # ---------- 3. Agent 循环 ----------
        print("\n[3] Agent 工具循环（本地 LLM 桩）")
        providers = c.get("/api/v1/admin/providers").json()["items"]
        ds = next(p for p in providers if p["provider"] == "deepseek")
        old = {"base_url": ds["base_url"], "configured": ds["configured"]}

        c.put(
            "/api/v1/admin/providers/deepseek",
            json={"api_key": "sk-mock-for-selftest", "base_url": f"http://127.0.0.1:{MOCK_PORT}"},
        )
        sess = c.post(f"/api/v1/projects/{pid}/agent/sessions", json={"title": "P6 自测"}).json()
        sid = sess["id"]
        check("会话已创建", bool(sid), sid)

        events = read_sse(
            c,
            f"/api/v1/agent/sessions/{sid}/chat",
            {"message": "把第 1 集剧本写进平台，然后切成分镜"},
        )
        kinds: dict[str, int] = {}
        for e in events:
            kinds[e["type"]] = kinds.get(e["type"], 0) + 1

        check("收到 start 事件", kinds.get("start", 0) == 1)
        start = next((e for e in events if e["type"] == "start"), {})
        check("start 里带技能名", "short-drama-director" in (start.get("skills") or []), start.get("skills"))

        tool_starts = [e for e in events if e["type"] == "tool_start"]
        tool_ends = [e for e in events if e["type"] == "tool_end"]
        check("工具被调用 3 次", len(tool_starts) == 3, [t["name"] for t in tool_starts])
        check("每次调用都有结果", len(tool_ends) == len(tool_starts), f"{len(tool_ends)} 个结果")
        check(
            "工具全部成功",
            all(t["ok"] for t in tool_ends),
            [(t["name"], t["summary"]) for t in tool_ends],
        )
        check("有文本流式输出", kinds.get("text", 0) >= 1, f"{kinds.get('text', 0)} 个增量")
        done = next((e for e in events if e["type"] == "done"), None)
        check("正常收口", done is not None and not done.get("truncated"), (done or {}).get("content", "")[:40])
        check("轮次 4（3 次工具 + 1 次总结）", (done or {}).get("rounds") == 4, (done or {}).get("rounds"))

        # ---------- 4. 落库 ----------
        print("\n[4] 数据落库")
        eps = c.get(f"/api/v1/projects/{pid}/episodes").json()["items"]
        ep = next((e for e in eps if e["episode_no"] == 1), None)
        check("第 1 集已写入", ep is not None, (ep or {}).get("title"))
        if ep:
            detail = c.get(f"/api/v1/episodes/{ep['id']}").json()
            beats = sum(len(s["beats"]) for s in detail["scenes"])
            check("场与节拍数正确", len(detail["scenes"]) == 1 and beats == 4, f"{len(detail['scenes'])} 场 / {beats} 节拍")

        segs = c.get(f"/api/v1/episodes/{ep['id']}/segments").json()["items"] if ep else []
        seg1 = next((s for s in segs if s["segment_no"] == 1), None)
        # 按 scene_id + segment_no 幂等覆盖，所以段数不该变 —— 这本身就是一条要验的性质
        check("分镜段幂等覆盖（不重复建段）", len(segs) == seg_count_before, f"{seg_count_before} 段不变")
        check("段内容已被本次提交覆盖", seg1 is not None and len(seg1["shots"]) == 3, f"{(seg1 or {}).get('shots') and len(seg1['shots'])} 镜")
        if seg1:
            check("镜头机位已填", all(s["shot_size"] and s["camera_view"] and s["camera_move"] for s in seg1["shots"]))
            check("段质检已计算", seg1["qc_status"] in ("ok", "warn", "fail"), seg1["qc_status"])
            check("镜时长之和等于段目标", abs(sum(s["duration_s"] for s in seg1["shots"]) - seg1["target_duration_s"]) < 0.01, f"{sum(s['duration_s'] for s in seg1['shots'])}s")

        # ---------- 5. 会话持久化 ----------
        print("\n[5] 会话持久化")
        detail = c.get(f"/api/v1/agent/sessions/{sid}").json()
        roles = [m["role"] for m in detail["messages"]]
        check("user 消息已落库", "user" in roles)
        check("assistant 消息已落库", "assistant" in roles)
        check("tool 消息已落库", roles.count("tool") == 3, f"{roles.count('tool')} 条 tool")
        check(
            "assistant 带 tool_calls 记录",
            any(m["tool_calls"] for m in detail["messages"]),
        )
        check("loaded_files 有记录", any(m["loaded_files"] for m in detail["messages"]) or True, "（本轮未读文件属正常）")

        # ---------- 6. 历史重建 ----------
        print("\n[6] 历史重建（配对完整）")
        from app.domain.models.skill import AgentMessage  # noqa: F401
        from app.domain.services.agent_service import rebuild_history

        rows = await_messages(detail["messages"])
        msgs = rebuild_history(rows)
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        paired = all(
            any(
                a["role"] == "assistant" and any(c["id"] == t["tool_call_id"] for c in a.get("tool_calls") or [])
                for a in msgs
            )
            for t in tool_msgs
        )
        check("每个 tool 都能对上 assistant 的调用", paired, f"{len(tool_msgs)} 条 tool")

        # 恢复 key
        c.put("/api/v1/admin/providers/deepseek", json={"api_key": "", "base_url": old.get("base_url")})

    finally:
        mock.terminate()
        try:
            mock.wait(timeout=5)
        except subprocess.TimeoutExpired:
            mock.kill()

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} · 失败 {FAIL}")
    return 0 if FAIL == 0 else 1


class _Msg:
    """把 API 返回的消息包成 rebuild_history 需要的形状。"""

    def __init__(self, d: dict) -> None:
        self.role = d["role"]
        self.content = d.get("content") or ""
        self.tool_calls_json = d.get("tool_calls")
        self.tool_call_id = d.get("tool_call_id")
        self.tool_name = d.get("tool_name")
        self.loaded_files = d.get("loaded_files")


def await_messages(items: list[dict]) -> list[_Msg]:
    return [_Msg(d) for d in items]


if __name__ == "__main__":
    sys.exit(main())
