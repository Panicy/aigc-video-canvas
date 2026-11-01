"""驱动内置智能体创作第 1 集，SSE 事件全量落日志。

用法：python3 scripts/agent_create_ep1.py <project_id> <session_id>
"""
import json
import sys
import urllib.request

op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = "http://127.0.0.1:8000/api/v1"
TOK = open("/tmp/adm.tok").read()
H = {"Content-Type": "application/json", "Authorization": f"Bearer {TOK}"}

pid, sid = sys.argv[1], sys.argv[2]

msg = (
    "现在正式创作第 1 集。题材：民国悬疑短剧《夜宴图》，90 秒竖屏，每段 10 秒以内。"
    "请按流程走：先用 upsert_episode 写第 1 集剧本（3 场左右，节拍数与镜头数一一对应），"
    "再用 upsert_segment 切分镜段（90 秒目标 ÷ 10 秒单段 = 9 段左右，每段 5-8 镜），"
    "最后用 canvas_from_episode 把整集铺到画布上。"
)

r = urllib.request.Request(
    f"{BASE}/agent/sessions/{sid}/chat",
    data=json.dumps({"message": msg}).encode(),
    headers=H,
    method="POST",
)
resp = op.open(r, timeout=590)
n = 0
for raw in resp:
    line = raw.decode("utf-8", "replace").strip()
    if not line.startswith("data: ") or line == "data: [DONE]":
        continue
    ev = json.loads(line[6:])
    n += 1
    t = ev.get("type")
    if t == "text":
        print(f"[{n:03d}] TEXT {ev.get('delta', '')}", flush=True)
    elif t == "tool_start":
        print(f"[{n:03d}] TOOL_START {ev.get('name')} {json.dumps(ev.get('args', {}), ensure_ascii=False)[:200]}", flush=True)
    elif t == "tool_end":
        print(f"[{n:03d}] TOOL_END {ev.get('name')} → {str(ev.get('summary') or ev.get('result'))[:200]}", flush=True)
    elif t == "error":
        print(f"[{n:03d}] ERROR {json.dumps(ev, ensure_ascii=False)[:400]}", flush=True)
    elif t == "done":
        print(f"[{n:03d}] DONE {json.dumps({k: v for k, v in ev.items() if k != 'type'}, ensure_ascii=False)[:300]}", flush=True)
    elif t in ("start", "round", "notice"):
        print(f"[{n:03d}] {t.upper()} {json.dumps(ev, ensure_ascii=False)[:200]}", flush=True)
print(f"共 {n} 个事件", flush=True)
