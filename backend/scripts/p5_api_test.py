"""P5 视频 API 链路自测：参数校验 → 无 key 拦截 → 假 key 提交 → 失败退款。

最后一段会用一把假 key 真的打一次 CompShare（401 即返回），
用来验证「上游拒绝 → 任务判失败 → 预占全额退回」这条最容易漏的路径。
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> bool:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✅' if ok else '❌'} {name}{(' · ' + extra) if extra else ''}")
    return ok


def main() -> int:
    print("=" * 64)
    print("P5 视频 API 链路自测")
    print("=" * 64)

    with httpx.Client(base_url=BASE, timeout=60, trust_env=False) as c:
        token = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
            "access_token"
        ]
        c.headers["Authorization"] = f"Bearer {token}"
        me = c.get("/api/v1/auth/me").json()

        providers = {p["provider"]: p for p in c.get("/api/v1/admin/providers").json()["items"]}
        print(f"\n[0] 供应商状态: " + ", ".join(f"{k}={v['configured']}" for k, v in providers.items()))

        # 保证有余额
        bal = c.get("/api/v1/billing/balance").json()
        if bal["available"] < 600:
            c.post(f"/api/v1/admin/users/{me['id']}/recharge", json={"points": 2000, "note": "P5 自测"})
            bal = c.get("/api/v1/billing/balance").json()
        print(f"     可用积分: {bal['available']}")

        project = next(
            p for p in c.get("/api/v1/projects").json()["items"] if p["status"] == "locked"
        )
        eps = c.get(f"/api/v1/projects/{project['id']}/episodes").json()["items"]
        ep = c.get(f"/api/v1/episodes/{eps[0]['id']}").json()
        scene_id = ep["scenes"][0]["id"]
        segs = c.get(f"/api/v1/scenes/{scene_id}/segments").json()["items"]
        seg = segs[0]
        print(f"     项目 {project['name']} · 段 {seg['segment_no']} ({seg['id']})")

        # ---------- 1. 模型目录含视频 ----------
        print("\n[1] 模型目录")
        catalog = c.get("/api/v1/models").json()["catalog"]
        check("目录含视频模型", len(catalog.get("video", [])) >= 2, str([v["model"] for v in catalog["video"]]))
        check("含默认视频模型", bool(catalog.get("default_video_model")), catalog.get("default_video_model"))

        # ---------- 2. 参数校验（此时没配 key，应优先报参数错） ----------
        print("\n[2] 参数校验（先于 key 检查）")
        base_payload = {
            "prompt": "中景转近景，雨夜堂屋，油灯冷光",
            "model": "MiniMax-H3",
            "resolution": "768P",
            "ratio": "9:16",
            "duration": 5,
        }

        r = c.post(f"/api/v1/projects/{project['id']}/generations/video", json={**base_payload, "duration": 3})
        body = r.json()
        check("3s 被拒", r.status_code == 422 and body.get("code") == "validation_error", body.get("message", "")[:50])

        r = c.post(f"/api/v1/projects/{project['id']}/generations/video", json={**base_payload, "duration": 31})
        check("31s 被拒", r.status_code == 422, r.json().get("message", "")[:50])

        r = c.post(f"/api/v1/projects/{project['id']}/generations/video", json={**base_payload, "resolution": "768p"})
        check("768p 小写被拒", r.status_code == 422, r.json().get("message", "")[:50])

        r = c.post(f"/api/v1/projects/{project['id']}/generations/video", json={**base_payload, "ratio": "2:1"})
        check("2:1 画幅被拒", r.status_code == 422, r.json().get("message", "")[:50])

        r = c.post(
            f"/api/v1/projects/{project['id']}/generations/video",
            json={**base_payload, "first_frame_asset_id": "X", "reference_asset_ids": ["Y"]},
        )
        check("首尾帧+参考图混用被拒", r.status_code == 422, r.json().get("message", "")[:50])

        r = c.post(f"/api/v1/projects/{project['id']}/generations/video", json={**base_payload, "prompt": ""})
        check("空提示词被拒", r.status_code == 422, r.json().get("message", "")[:40])

        # ---------- 3. 未配 key ----------
        print("\n[3] 未配 key 的拦截")
        if providers["compshare"]["configured"]:
            print("     （已配 key，跳过）")
        else:
            r = c.post(f"/api/v1/projects/{project['id']}/generations/video", json=base_payload)
            body = r.json()
            check("未配 key → 503", r.status_code == 503 and body.get("code") == "provider_not_configured")
            check("提示指向管理后台", "管理后台" in (body.get("hint") or ""), body.get("hint", "")[:50])

        # ---------- 4. 配假 key，验证预占与失败退款 ----------
        print("\n[4] 假 key 提交 → 上游拒绝 → 全额退款")
        c.put("/api/v1/admin/providers/compshare", json={"api_key": "sk-fake-for-selftest-0001"})
        after_cfg = {p["provider"]: p for p in c.get("/api/v1/admin/providers").json()["items"]}
        check("假 key 已入库", after_cfg["compshare"]["configured"], after_cfg["compshare"]["key_hint"])

        before = c.get("/api/v1/billing/balance").json()
        r = c.post(
            f"/api/v1/projects/{project['id']}/generations/video",
            json={**base_payload, "segment_id": seg["id"], "force": True},
        )
        if not check("提交成功", r.status_code == 201, r.text[:160]):
            c.put("/api/v1/admin/providers/compshare", json={"api_key": ""})
            return 1

        task = r.json()
        tid = task["id"]
        print(f"     任务 {tid} 预占 {task['points_reserved']} 点（5s×{task['params'].get('per_second_points')}）")
        mid = c.get("/api/v1/billing/balance").json()
        check(
            "预占正确",
            mid["frozen"] == task["points_reserved"]
            and mid["available"] == before["available"] - task["points_reserved"],
            f"可用 {mid['available']} 冻 {mid['frozen']}",
        )

        print("     等待上游返回…")
        final = None
        for _ in range(50):
            time.sleep(2)
            st = c.get(f"/api/v1/generations/{tid}").json()
            if st["status"] in ("succeeded", "failed", "cancelled"):
                final = st
                break

        if final is None:
            check("任务到终态", False, "超时")
        else:
            print(f"     终态 {final['status']} · {final.get('error_message') or ''}")
            check("假 key 被上游拒绝（任务失败）", final["status"] == "failed")
            check("失败原因可读", bool(final.get("error_code")), str(final.get("error_code")))

            end = c.get("/api/v1/billing/balance").json()
            check("冻结已归零", end["frozen"] == 0, str(end["frozen"]))
            check("可用余额全额退回", end["available"] == before["available"], f"{before['available']} → {end['available']}")

            ledger = [x for x in c.get("/api/v1/billing/ledger?limit=20").json()["items"] if x["task_id"] == tid]
            kinds = [x["kind"] for x in ledger]
            check("流水含 reserve + refund", "reserve" in kinds and "refund" in kinds, str(kinds))

        # ---------- 清场 ----------
        c.put("/api/v1/admin/providers/compshare", json={"api_key": ""})
        cleaned = {p["provider"]: p for p in c.get("/api/v1/admin/providers").json()["items"]}
        check("假 key 已清除", not cleaned["compshare"]["configured"])

    print("\n" + "=" * 64)
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    for f in FAIL:
        print(f"  - {f}")
    print("=" * 64)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
