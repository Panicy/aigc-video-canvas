"""P2 画布自测：导入 ToonFlow、乐观锁冲突、版本恢复、从分集生成、节点估价。

用法：uv run python scripts/p2_selftest.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"
TOONFLOW = Path("/Users/xilanli/项目/贵州拓肯/aigc/video1/画布1.json")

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


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
    tok = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
        "access_token"
    ]
    c.headers["Authorization"] = f"Bearer {tok}"

    projects = c.get("/api/v1/projects").json()["items"]
    project = next((p for p in projects if p["status"] == "locked"), projects[0])
    pid = project["id"]
    print(f"项目：{project['name']} ({pid})\n")

    # ---------- 1. 字典 ----------
    print("[1] 画布字典")
    meta = c.get("/api/v1/canvas-meta").json()
    kinds = [k["kind"] for k in meta["node_kinds"]]
    check("节点类型齐全", set(kinds) >= {"text", "asset", "image", "video", "compose"}, kinds)
    check("机位预设有 13 个", len(meta["camera_presets"]) == 13, len(meta["camera_presets"]))
    check("视频档位齐全", len(meta["video"]["resolutions"]) == 5 and len(meta["video"]["ratios"]) == 7)

    # ---------- 2. 导入 ToonFlow ----------
    print("\n[2] 导入 ToonFlow 工程")
    raw = json.loads(TOONFLOW.read_text(encoding="utf-8"))
    created = c.post(
        f"/api/v1/projects/{pid}/canvases/import",
        json={"doc": raw, "name": "ToonFlow 导入", "format": "auto"},
    )
    check("导入返回 201", created.status_code == 201, created.status_code)
    data = created.json()
    canvas_id = data["id"]
    check("节点 2 / 连线 1", data["node_count"] == 2 and data["edge_count"] == 1,
          f"{data['node_count']} / {data['edge_count']}")

    report = data.get("report") or {}
    check("报告识别为 toonflow", report.get("source") == "toonflow", report.get("source"))
    check("报告有告警（未接入模型）", len(report.get("warnings") or []) >= 2, len(report.get("warnings") or []))

    doc = data["doc"]
    text_node = next((n for n in doc["nodes"] if n["kind"] == "text"), None)
    video_node = next((n for n in doc["nodes"] if n["kind"] == "video"), None)
    check("文本节点标题带过来", text_node is not None and "回魂验骨" in text_node["data"]["title"],
          (text_node or {}).get("data", {}).get("title"))
    check("分辨率 480p → 480P", video_node["data"]["resolution"] == "480P", video_node["data"]["resolution"])
    check("画幅 9:16", video_node["data"]["ratio"] == "9:16", video_node["data"]["ratio"])
    check("时长 4s", video_node["data"]["duration"] == 4, video_node["data"]["duration"])
    check("模型字符串化 JSON 已解析", video_node["data"]["model"] == "seedance-2.5" and video_node["data"]["provider"] == "apiMart",
          f"{video_node['data']['provider']}/{video_node['data']['model']}")
    check("未接入模型有节点级提示", any("未接入" in x for x in (video_node["data"].get("_issues") or [])),
          video_node["data"].get("_issues"))
    edge = doc["edges"][0]
    check("连线 source_type 推断为 STRING", edge["data"]["source_type"] == "STRING",
          edge["data"]["source_type"])

    # ---------- 3. 估价 ----------
    print("\n[3] 节点估价")
    prices = data.get("prices") or {}
    check("价格表非空", len(prices) > 0, f"{len(prices)} 条")
    est = video_node.get("estimate") or {}
    expect = prices.get("video:480P", 0) * 4
    check("视频估价 = 单价 × 秒数", est.get("points") == expect, f"{est.get('points')} vs 期望 {expect}")

    # ---------- 4. 乐观锁冲突 ----------
    print("\n[4] 保存与冲突")
    v1 = c.put(f"/api/v1/canvases/{canvas_id}", json={"doc": doc, "base_revision": 1})
    check("正常保存", v1.status_code == 200, v1.status_code)
    rev2 = v1.json()["head_revision"]
    check("版本号递增", rev2 == 2, rev2)

    # 用旧版本号再存一次 → 409
    stale = c.put(f"/api/v1/canvases/{canvas_id}", json={"doc": doc, "base_revision": 1})
    check("旧版本号保存被拒 409", stale.status_code == 409, stale.status_code)
    detail = stale.json().get("detail") or {}
    check("409 带回当前版本号", detail.get("current_revision") == rev2, detail.get("current_revision"))
    check("409 带回最新文档", (detail.get("latest") or {}).get("doc") is not None)

    # ---------- 5. 版本 ----------
    print("\n[5] 版本快照与恢复")
    versions = c.get(f"/api/v1/canvases/{canvas_id}/versions").json()["items"]
    check("有历史版本", len(versions) >= 1, f"{len(versions)} 个")

    # 改点东西再存，制造差异
    doc2 = json.loads(json.dumps(doc))
    doc2["nodes"][0]["data"]["title"] = "改过的标题"
    saved2 = c.put(f"/api/v1/canvases/{canvas_id}", json={"doc": doc2, "base_revision": rev2})
    rev3 = saved2.json()["head_revision"]

    restored = c.post(f"/api/v1/canvases/{canvas_id}/versions/{rev2}/restore")
    check("恢复旧版成功", restored.status_code == 200, restored.status_code)
    restored_doc = restored.json()["doc"]
    check("恢复后标题回到旧值", restored_doc["nodes"][0]["data"]["title"] != "改过的标题",
          restored_doc["nodes"][0]["data"]["title"][:24])
    check("恢复也升版本号", restored.json()["head_revision"] > rev3, restored.json()["head_revision"])

    # ---------- 6. 从分集生成 ----------
    print("\n[6] 从分集铺开画布")
    eps = c.get(f"/api/v1/projects/{pid}/episodes-for-canvas").json()["items"]
    if eps:
        ep = eps[0]
        made = c.post(f"/api/v1/projects/{pid}/canvases/from-episode", json={"episode_id": ep["id"]})
        check("生成成功", made.status_code == 201, made.status_code)
        m = made.json()
        rep = m.get("report") or {}
        segs = rep.get("segments", 0)
        check("节点数 = 1 剧本 + N 段", m["node_count"] == 1 + segs, f"{segs} 段 → {m['node_count']} 节点")
        check("连线数 = 段数", m["edge_count"] == segs, m["edge_count"])
        vnodes = [n for n in m["doc"]["nodes"] if n["kind"] == "video"]
        if vnodes:
            check("视频节点绑定了段", all(n["data"].get("segment_id") for n in vnodes))
            check("提示词从镜头机位拼出", all(n["data"]["prompt"] for n in vnodes),
                  vnodes[0]["data"]["prompt"][:40])
            check("时长夹到 4~30", all(4 <= n["data"]["duration"] <= 30 for n in vnodes),
                  [n["data"]["duration"] for n in vnodes][:5])
    else:
        check("分集存在", False, "项目没有分集，跳过")

    # ---------- 7. 越权 ----------
    print("\n[7] 越权与异常")
    bad = c.get("/api/v1/canvases/01M5ZZZZZZZZZZZZZZZZZZZZZZ")
    check("不存在的画布 404", bad.status_code == 404, bad.status_code)
    bad2 = c.put(f"/api/v1/canvases/{canvas_id}", json={"doc": {"nodes": "x"}})
    check("doc 不是对象报错", bad2.status_code in (400, 422), bad2.status_code)

    # 清理自测产生的画布
    c.delete(f"/api/v1/canvases/{canvas_id}")
    if eps:
        try:
            c.delete(f"/api/v1/canvases/{made.json()['id']}")
        except Exception:  # noqa: BLE001
            pass

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} · 失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
