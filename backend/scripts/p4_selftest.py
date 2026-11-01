"""P4 端到端自测：充值 → 出图 → 落盘 → 回写镜头 → 结算 → 签名校验。

全部走真实 HTTP 接口，不绕过业务层。
用 mock provider 跑，证明的是「平台自己的逻辑」正确，与供应商无关。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
from base64 import urlsafe_b64encode
from pathlib import Path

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


def client(token: str | None = None) -> httpx.Client:
    c = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
    if token:
        c.headers["Authorization"] = f"Bearer {token}"
    return c


def login() -> tuple[str, str]:
    with client() as c:
        r = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        data = r.json()
        return data["access_token"], data["user"]["id"]


def pick_project(c: httpx.Client) -> dict:
    items = c.get("/api/v1/projects").json()["items"]
    locked = [p for p in items if p["status"] == "locked"]
    if not locked:
        raise SystemExit("没有已锁项目，先跑一次 P1 锁流程")
    return locked[0]


def pick_shot(c: httpx.Client, project_id: str) -> tuple[str, str, str] | None:
    """返回 (episode_id, scene_id, shot_id)"""
    eps = c.get(f"/api/v1/projects/{project_id}/episodes").json()["items"]
    if not eps:
        return None
    ep = c.get(f"/api/v1/episodes/{eps[0]['id']}").json()
    if not ep["scenes"]:
        return None
    scene = ep["scenes"][0]
    segs = c.get(f"/api/v1/scenes/{scene['id']}/segments").json()["items"]
    if not segs or not segs[0].get("shots"):
        return None
    return ep["id"], scene["id"], segs[0]["shots"][0]["id"]


def main() -> int:
    print("=" * 66)
    print("P4 资产与图片生成链路自测")
    print("=" * 66)

    token, user_id = login()
    c = client(token)

    # ---- 1. 模型目录 ----
    print("\n[1] 模型目录")
    models = c.get("/api/v1/models").json()
    check("模型目录可读", len(models["catalog"]["image"]) >= 7, f"{len(models['catalog']['image'])} 个模型")
    mock_model = [m for m in models["catalog"]["image"] if m["provider"] == "mock"][0]["model"]
    check("存在 mock 模型", bool(mock_model), mock_model)
    providers = {p["provider"]: p["configured"] for p in models["providers"]}
    print(f"     供应商就绪状态: {providers}")

    # ---- 2. 充值 ----
    print("\n[2] 积分充值")
    before = c.get("/api/v1/billing/balance").json()
    print(f"     充值前: 可用 {before['available']} / 冻结 {before['frozen']}")
    if before["available"] < 50:
        r = c.post(
            f"/api/v1/admin/users/{user_id}/recharge",
            json={"points": 100, "note": "P4 自测充值"},
        )
        check("管理员充值成功", r.status_code == 200, r.text[:120])
    after = c.get("/api/v1/billing/balance").json()
    check("余额已到账", after["available"] >= 50, f"可用 {after['available']}")

    project = pick_project(c)
    print(f"     项目: {project['name']} ({project['id']})")

    target = pick_shot(c, project["id"])
    if target is None:
        print("\n⚠️  该项目还没有分镜镜头，跳过「回写镜头」用例")
        target_kind, target_id = "project", project["id"]
    else:
        target_kind, target_id = "shot", target[2]
        print(f"     出图目标: shot {target_id}")

    # ---- 3. 提交出图 ----
    print("\n[3] 提交图片生成（mock）")
    balance_before = c.get("/api/v1/billing/balance").json()
    payload = {
        "prompt": "竖屏特写：林渊站在堂屋门槛边，油灯从左侧打光，冷调，雨夜，写实",
        "model": mock_model,
        "aspect_ratio": "9:16",
        "target_kind": target_kind,
        "target_id": target_id,
        "created_via": "selftest",
        "force": True,
    }
    r = c.post(f"/api/v1/projects/{project['id']}/generations/image", json=payload)
    if not check("任务提交成功", r.status_code == 201, r.text[:200]):
        return 1
    task = r.json()
    task_id = task["id"]
    print(f"     任务 {task_id} · {task['status']} · 预占 {task['points_reserved']} 点")

    mid = c.get("/api/v1/billing/balance").json()
    check(
        "提交即预占积分",
        mid["frozen"] >= task["points_reserved"] and mid["available"] == balance_before["available"] - task["points_reserved"],
        f"可用 {mid['available']} / 冻结 {mid['frozen']}",
    )

    # ---- 4. 幂等 ----
    print("\n[4] 幂等窗口（Agent 重试不重复扣费）")
    idem_payload = {**payload, "prompt": payload["prompt"] + "｜幂等探针", "force": False}
    a1 = c.post(f"/api/v1/projects/{project['id']}/generations/image", json=idem_payload).json()
    a2 = c.post(f"/api/v1/projects/{project['id']}/generations/image", json=idem_payload).json()
    check("重复提交复用同一任务", a1["id"] == a2["id"], f"{a1['id'][-8:]} == {a2['id'][-8:]}")

    forced = c.post(
        f"/api/v1/projects/{project['id']}/generations/image",
        json={**idem_payload, "force": True},
    ).json()
    check("force=true 可强制重出", forced["id"] != a1["id"], f"新任务 {forced['id'][-8:]}")

    # ---- 5. 等任务完成 ----
    print("\n[5] 轮询至终态")
    deadline = time.time() + 90
    final = None
    seen: list[str] = []
    while time.time() < deadline:
        st = c.get(f"/api/v1/generations/{task_id}").json()
        if not seen or seen[-1] != st["status"]:
            seen.append(st["status"])
            print(f"     → {st['status']} ({st['progress']}%)")
        if st["status"] in ("succeeded", "failed", "cancelled"):
            final = st
            break
        time.sleep(1.5)

    if not check("任务到达终态", final is not None, " → ".join(seen)):
        return 1
    if not check("任务成功", final["status"] == "succeeded", final.get("error_message") or ""):
        return 1

    # ---- 6. 资产落盘 ----
    print("\n[6] 资产落盘")
    check("返回 asset_id", bool(final["asset_id"]), final["asset_id"] or "")
    asset = c.get(f"/api/v1/assets/{final['asset_id']}").json()
    check("资产类型为 image", asset["kind"] == "image", asset["mime"])
    check("记录了尺寸", bool(asset["width"] and asset["height"]), f"{asset['width']}×{asset['height']}")
    check("生成了缩略图", bool(asset["thumb_url"]))
    check("来源标记为 generated", asset["source"] == "generated")

    # 文件真的在磁盘上
    files = list(Path("data/assets").rglob("*"))
    real_files = [f for f in files if f.is_file() and f.suffix != ".part"]
    check("磁盘上确有文件", len(real_files) > 0, f"{len(real_files)} 个文件 / {sum(f.stat().st_size for f in real_files)//1024} KB")

    # ---- 7. 签名 URL ----
    print("\n[7] 签名访问")
    raw_url = asset["url"]
    r = c.get(raw_url)
    img_bytes = r.content
    check("签名 URL 可下载", r.status_code == 200, f"{len(img_bytes)//1024} KB / {r.headers.get('content-type')}")
    check("下载内容是合法图片", img_bytes[:4] in (b"\x89PNG", b"\xff\xd8\xff", b"RIFF"))

    bad = raw_url[:-4] + "beef"
    r = c.get(bad)
    check("篡改签名被拒", r.status_code == 403, f"HTTP {r.status_code}")

    r = c.get(raw_url.split("?")[0] + "?exp=1&sig=x")
    check("过期/伪造签名被拒", r.status_code == 403, f"HTTP {r.status_code}")

    # ---- 8. 回写镜头 ----
    if target is not None:
        print("\n[8] 分镜图回写镜头")
        segs = c.get(f"/api/v1/scenes/{target[1]}/segments").json()["items"]
        shot = segs[0]["shots"][0]
        # 同一镜头发了多张时是"最后一张赢了"，所以只断言已回写、且指向真实资产
        check("shot.keyframe_asset_id 已回写", bool(shot["keyframe_asset_id"]), shot["keyframe_asset_id"] or "空")
        if shot["keyframe_asset_id"]:
            r = c.get(f"/api/v1/assets/{shot['keyframe_asset_id']}")
            check("回写的资产可读", r.status_code == 200, r.json().get("mime", ""))

    # ---- 9. 结算 ----
    print("\n[9] 结算与流水")
    end_bal = c.get("/api/v1/billing/balance").json()
    spent = balance_before["available"] - end_bal["available"]
    check("冻结归零", end_bal["frozen"] == 0, f"冻结 {end_bal['frozen']}")
    check(
        "积分按任务扣减",
        spent >= final["points_estimated"],
        f"共扣 {spent} 点（本任务 {final['points_estimated']}）",
    )
    check(
        "累计消耗已记账",
        end_bal["lifetime_consumed"] >= final["points_estimated"],
        str(end_bal["lifetime_consumed"]),
    )

    ledger = c.get("/api/v1/billing/ledger?limit=10").json()["items"]
    kinds = [x["kind"] for x in ledger]
    check("流水含 reserve", "reserve" in kinds, str(kinds[:4]))
    check("流水含 settle", "settle" in kinds, str(kinds[:4]))

    # ---- 10. 余额不足 ----
    print("\n[10] 余额不足拦截")
    # 临时把余额扣到 0
    if end_bal["available"] > 0:
        c.post(
            f"/api/v1/admin/users/{user_id}/recharge",
            json={"points": -end_bal["available"], "note": "自测清空"},
        )
    zero = c.get("/api/v1/billing/balance").json()
    check("余额已清零", zero["available"] == 0, str(zero["available"]))
    r = c.post(
        f"/api/v1/projects/{project['id']}/generations/image",
        json={
            "prompt": "余额不足测试",
            "model": mock_model,
            "aspect_ratio": "9:16",
            "target_kind": "project",
            "target_id": project["id"],
        },
    )
    check("余额不足返回 402", r.status_code == 402, r.json().get("code", ""))
    r = c.post(f"/api/v1/admin/users/{user_id}/recharge", json={"points": 200, "note": "自测恢复"})
    restored = c.get("/api/v1/billing/balance").json()
    check("恢复余额", restored["available"] >= 200, str(restored["available"]))

    # ---- 11. 参数校验 ----
    print("\n[11] 参数校验")
    r = c.post(
        f"/api/v1/projects/{project['id']}/generations/image",
        json={"prompt": "", "model": mock_model},
    )
    check("空提示词被拒", r.status_code == 422, r.json().get("code", ""))

    r = c.post(
        f"/api/v1/projects/{project['id']}/generations/image",
        json={"prompt": "x" * 7001, "model": mock_model},
    )
    check("超 7000 字符被拒", r.status_code == 422, str(r.json().get("detail", {}).get("chars")))

    r = c.post(
        f"/api/v1/projects/{project['id']}/generations/image",
        json={"prompt": "test", "model": mock_model, "aspect_ratio": "5:1"},
    )
    check("非法画幅被拒", r.status_code == 422, r.json().get("hint", "")[:60])

    r = c.post(
        f"/api/v1/projects/{project['id']}/generations/image",
        json={"prompt": "test", "model": "gpt-image-2", "aspect_ratio": "9:16"},
    )
    check("未配 key 调用真接口给出明确错误", r.status_code == 503 and r.json().get("code") == "provider_not_configured", r.json().get("message", "")[:60])

    # ---- 12. 资产列表与用量 ----
    print("\n[12] 资产库")
    assets = c.get(f"/api/v1/projects/{project['id']}/assets").json()
    check("资产列表可读", assets["total"] >= 1, f"{assets['total']} 个")
    storage = c.get(f"/api/v1/projects/{project['id']}/storage").json()
    check(
        "存储用量可读",
        storage["used_bytes"] > 0,
        f"{storage['used_bytes']//1024} KB / 配额 {storage['quota_bytes']//1024**3} GB",
    )

    # ---- 13. 上传素材 ----
    print("\n[13] 上传素材")
    up = c.post(
        f"/api/v1/projects/{project['id']}/assets/upload",
        files={"file": ("test-char.png", img_bytes, "image/png")},
        data={"role": "character", "anchor_code": "@CHR-999", "name": "自测角色"},
    )
    check("上传成功", up.status_code == 201, up.text[:120])
    if up.status_code == 201:
        ua = up.json()
        check("按角色归类", ua["role"] == "character")
        check("锚点已记录", ua["anchor_code"] == "@CHR-999")
        r = c.get(ua["url"])
        check("上传资产可访问", r.status_code == 200)
        cov = c.get(f"/api/v1/projects/{project['id']}/assets/coverage").json()
        check("接线单覆盖视图可用", "@CHR-999" in cov["anchors"], str(list(cov["anchors"])[:3]))

    # ---- 收尾 ----
    print("\n" + "=" * 66)
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    if FAIL:
        print("失败项:")
        for f in FAIL:
            print(f"  - {f}")
    print("=" * 66)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
