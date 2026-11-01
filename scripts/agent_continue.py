"""续跑：让智能体接着上一轮把整集铺到画布。"""
import json
import sys
import urllib.request

op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = "http://127.0.0.1:8000/api/v1"
TOK = open("/tmp/adm.tok").read()
H = {"Content-Type": "application/json", "Authorization": f"Bearer {TOK}"}

sid = sys.argv[1]
msg = sys.argv[2] if len(sys.argv) > 2 else "继续"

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
print(f"共 {n} 个事件", flush=True)
