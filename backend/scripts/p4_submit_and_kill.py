"""提交一个 mock 出图任务后，立刻 kill -9 后端进程。

用来验证：租约 + 启动恢复是否真的能让任务在进程崩溃后继续跑完。
用法：uv run python scripts/p4_submit_and_kill.py
"""

from __future__ import annotations

import os
import signal
import subprocess
import time

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "admin@local.dev"
PASSWORD = "admin12345"


def backend_pids() -> list[int]:
    out = subprocess.run(
        ["lsof", "-nP", "-iTCP:8000", "-sTCP:LISTEN", "-t"],
        capture_output=True,
        text=True,
    ).stdout
    return [int(x) for x in out.split() if x.strip().isdigit()]


def main() -> int:
    with httpx.Client(base_url=API, timeout=20, trust_env=False) as c:
        token = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()[
            "access_token"
        ]
        c.headers["Authorization"] = f"Bearer {token}"

        projects = c.get("/api/v1/projects").json()["items"]
        project = next(p for p in projects if p["status"] == "locked")

        r = c.post(
            f"/api/v1/projects/{project['id']}/generations/image",
            json={
                "prompt": "重启恢复测试：雨夜堂屋，油灯冷光，中景斜角，写实",
                "model": "mock-image-1",
                "aspect_ratio": "9:16",
                "target_kind": "project",
                "target_id": project["id"],
                "force": True,
                "created_via": "recovery-test",
            },
        )
        task = r.json()
        print(f"TASK_ID={task['id']}")
        print(f"提交后状态={task['status']} 预占={task['points_reserved']}")

    time.sleep(0.35)  # 让 worker 把它领起来，进入 submitted/running
    pids = backend_pids()
    print(f"后端进程: {pids}")
    for pid in pids:
        os.kill(pid, signal.SIGKILL)
        print(f"  kill -9 {pid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
