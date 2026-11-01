"""诊断 v2：先按「数据库实际集数」找目标项目（截图说 39 集/计划40），再查 33~40 集 status。"""

import asyncio
import sys

sys.path.insert(0, ".")

from sqlalchemy import func, select

from app.db.session import session_scope
from app.domain.models.project import Project
from app.domain.models.script import ScriptEpisode


async def main():
    async with session_scope() as s:
        projects = (await s.scalars(select(Project))).all()
        counts = []
        for p in projects:
            n = await s.scalar(
                select(func.count()).select_from(ScriptEpisode).where(ScriptEpisode.project_id == p.id)
            )
            if n and n > 0:
                counts.append((n, p.id, p.name, getattr(p, "episode_count", None)))

        counts.sort(reverse=True)
        print("=== 各项目实际集数（>0） ===")
        for n, pid, name, plan in counts:
            print(f"  {n:>3} 集  plan={plan}  {pid}  {name!r}")

        # 挑集数最多的
        n, pid, name, plan = counts[0]
        print(f"\n=== 目标项目 {pid}（{name!r}）plan={plan}，实际 {n} 集 ===")

        rows = (await s.scalars(
            select(ScriptEpisode).where(ScriptEpisode.project_id == pid)
            .order_by(ScriptEpisode.episode_no)
        )).all()
        print("  集号序列:", [e.episode_no for e in rows])
        print("  缺失的集号:", [i for i in range(1, (plan or n) + 1) if i not in {e.episode_no for e in rows}])
        print("\n  33~40 集 status:")
        for e in rows:
            if 33 <= e.episode_no <= 40:
                flag = "  <-- 缺正文" if e.status != "draft" else ""
                print(f"    第{e.episode_no:>2}集  status={e.status!r:12}  title={e.title!r}  updated={str(e.updated_at)[:19]}{flag}")

        print("\n=== 第 37 集 raw ===")
        e37 = next((e for e in rows if e.episode_no == 37), None)
        if e37 is None:
            print("  !! 数据库里根本没有第 37 集记录")
        else:
            for k in ("episode_no", "status", "title", "logline", "target_duration_s", "body", "updated_at"):
                v = getattr(e37, k, None)
                if k == "body":
                    v = f"<{len(v or '')} 字>" if v else "<空>"
                print(f"    {k} = {v!r}")


asyncio.run(main())
