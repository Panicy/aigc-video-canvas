"""P3 导演层链路自测：建集 → 切分镜（含故意违规）→ 覆盖率 → 编译 → 质检。

用法：uv run python scripts/p3_selftest.py
"""

from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8000"
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"


def show(title: str, data: object, limit: int = 1200) -> None:
    print(f"\n=== {title} ===")
    text = json.dumps(data, ensure_ascii=False, indent=2)
    print(text[:limit])


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        r = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        token = r.json()["access_token"]
        c.headers["Authorization"] = f"Bearer {token}"

        projects = c.get("/api/v1/projects").json()["items"]
        locked = [p for p in projects if p["status"] == "locked"]
        if not locked:
            print("没有已锁项目，先跑 ui_flow 或手动锁一个")
            return 2
        project = locked[0]
        pid = project["id"]
        print(f"使用项目：{project['name']} ({pid}) 时长 {project['target_duration_s']}s")

        # ---- 1. 建集 ----
        ep_no = input_episode_no(c, pid)
        r = c.post(
            f"/api/v1/projects/{pid}/episodes",
            json={"episode_no": ep_no, "title": "回魂验骨", "target_duration_s": 90},
        )
        if r.status_code == 201:
            episode = r.json()
            print(f"[1] 建集成功：第{episode['episode_no']}集 {episode['id']}")
        elif r.status_code == 422:
            print(f"[1] 集已存在或校验失败：{r.json().get('code')}")
            eps = c.get(f"/api/v1/projects/{pid}/episodes").json()["items"]
            episode = [e for e in eps if e["episode_no"] == ep_no][0]
        else:
            print("[1] 建集失败", r.status_code, r.text[:300])
            return 1
        eid = episode["id"]

        # ---- 2. 整集写入（1 场 6 节拍）----
        payload = {
            "project_id": pid,
            "episode_no": ep_no,
            "title": "回魂验骨",
            "logline": "林渊被裁员后回魂验骨，反杀赵敏",
            "target_duration_s": 90,
            "scenes": [
                {
                    "scene_no": 1,
                    "location": "堂屋",
                    "time_of_day": "夜",
                    "int_ext": "内景",
                    "dramatic_goal": "赵敏当众宣判林渊出局，林渊亮出验骨结果反杀",
                    "power_geometry": "赵敏立于高台俯视，林渊在堂下仰视",
                    "characters": ["林渊", "赵敏", "陈默"],
                    "beats": [
                        {"beat_no": 1, "kind": "action", "action": "暴雨砸在土坯房顶", "est_seconds": 2},
                        {"beat_no": 2, "kind": "dialogue", "characters": ["赵敏"], "dialogue": "你考的工作现在是我的了", "tone": "宣判·一字一顿", "est_seconds": 4},
                        {"beat_no": 3, "kind": "emotion", "characters": ["林渊"], "action": "林渊指节捏紧，指腹泛白", "est_seconds": 3},
                        {"beat_no": 4, "kind": "dialogue", "characters": ["林渊"], "dialogue": "验骨的结果，你不敢看", "tone": "冷硬", "est_seconds": 4},
                        {"beat_no": 5, "kind": "action", "characters": ["陈默"], "action": "陈默把骨尺拍在桌上", "est_seconds": 3},
                        {"beat_no": 6, "kind": "emotion", "characters": ["赵敏"], "action": "赵敏后退半步，笑容僵住", "est_seconds": 3},
                    ],
                }
            ],
        }
        r = c.put(f"/api/v1/episodes/{eid}", json=payload)
        if r.status_code != 200:
            print("[2] 整集写入失败", r.status_code, r.text[:400])
            return 1
        detail = r.json()
        scene = detail["scenes"][0]
        print(f"[2] 整集写入成功：{len(detail['scenes'])} 场 / {detail['beat_total']} 节拍 / 估时 {detail['est_seconds']}s")
        sid = scene["id"]
        print(f"    scene_id={sid}")

        # ---- 3. 切段（故意留 M1/M2/M5 违规）----
        seg_payload = {
            "project_id": pid,
            "scene_id": sid,
            "segment_no": 1,
            "beat_start": 1,
            "beat_end": 3,
            "target_duration_s": 9,
            "shots": [
                {
                    "shot_no": 1,
                    "beat_start": 1,
                    "beat_end": 1,
                    "duration_s": 2,
                    "shot_size": "中景",
                    "camera_view": "侧面90°",
                    "camera_move": "固定",
                    "anchor_character": "林渊",
                    "action": "林渊蜷在土炕边",
                    "sound": "雨砸瓦顶",
                    "light": "油灯偏左，冷调",
                },
                {
                    "shot_no": 2,
                    "beat_start": 2,
                    "beat_end": 2,
                    "duration_s": 3,
                    "shot_size": "中景",
                    "camera_view": "侧面90°",
                    "camera_move": "固定",
                    "anchor_character": "赵敏",
                    "action": "赵敏站在高台俯视",
                    "dialogue": "你考的工作现在是我的了",
                    "tone": "宣判·一字一顿",
                },
                {
                    "shot_no": 3,
                    "beat_start": 3,
                    "beat_end": 3,
                    "duration_s": 2,
                    "shot_size": "近景",
                    "camera_view": "斜角30-60°",
                    "camera_move": "急速推镜",
                    "anchor_character": "林渊",
                    "action": "指节捏紧，指腹泛白",
                },
            ],
        }
        r = c.put("/api/v1/segments", json=seg_payload)
        if r.status_code != 200:
            print("[3] 切段失败", r.status_code, r.text[:500])
            return 1
        seg = r.json()
        print(f"[3] 段写入成功：{seg['shot_count']} 镜 / 镜时长和 {seg['shot_seconds']}s / 目标 {seg['target_duration_s']}s / qc={seg['qc_status']}")

        # ---- 4. 节拍覆盖率 ----
        cov = c.get(f"/api/v1/episodes/{eid}/beat-coverage").json()
        sc = cov["scenes"][0]
        print(f"[4] 覆盖率：节拍 {sc['beat_total']} / 段 {sc['segment_count']} / 缺 {sc['missing']} / ready={sc['ready']}")

        # ---- 5. 质检 ----
        qc = c.post(f"/api/v1/segments/{seg['id']}/qc").json()
        print(f"[5] 质检结果 qc_status={qc['qc_status']} counts={qc['counts']}")
        for i in qc["issues"]:
            print(f"    [{i['severity'].upper()}] {i['rule']}: {i['message']}")
            if i.get("hint"):
                print(f"            → {i['hint']}")

        # ---- 6. 编译七段式 ----
        comp = c.post(f"/api/v1/segments/{seg['id']}/compile").json()
        print(f"\n[6] 编译：{comp['chars']} {comp['unit']} / 预算 {comp['budget']['soft']}~{comp['budget']['hard']} / qc={comp['qc_status']}")
        print("---- 七段式正文 ----")
        print(comp["text"])
        print("---- 分栏预算 ----")
        for s in comp["sections"]:
            flag = "超" if s["over"] else "  "
            print(f"  {s['code']} {s['title']:<12} {s['chars']:>4}/{s['quota']:<4} {flag}")

        # ---- 7. 枚举越界应被拒 ----
        bad = dict(seg_payload)
        bad["segment_no"] = 99
        bad["shots"] = [{"shot_no": 1, "duration_s": 2, "shot_size": "史诗大远景", "camera_view": "斜角30-60°", "camera_move": "固定"}]
        r = c.put("/api/v1/segments", json=bad)
        print(f"\n[7] 非法景别被拒：status={r.status_code} code={r.json().get('code')}")
        if r.status_code == 422:
            print(f"    hint: {r.json().get('hint')}")

    return 0


def input_episode_no(c: httpx.Client, pid: str) -> int:
    eps = c.get(f"/api/v1/projects/{pid}/episodes").json()["items"]
    used = {e["episode_no"] for e in eps}
    n = 1
    while n in used:
        n += 1
    return n


if __name__ == "__main__":
    raise SystemExit(main())
