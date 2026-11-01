"""试写并落库第37集：用收紧后的 write_episode（5 次重试 + 字数上下限），
验证大脑模型现在能写出接近 90s 的稿子，并直接落库填补缺正文。"""

import asyncio
import sys

sys.path.insert(0, ".")

from sqlalchemy import select

from app.db.session import session_scope
from app.domain.models.script import ScriptEpisode
from app.domain.models.user import AppUser
from app.domain.services import script_writer_service as sws

PID = "01M67ZBJ691XN0AW14J0SA8KZB"
MODEL = "spark-x2.6"


async def main():
    async with session_scope() as s:
        user = (await s.scalars(select(AppUser).where(AppUser.email == "admin"))).first()
        e37 = (await s.scalars(
            select(ScriptEpisode).where(
                ScriptEpisode.project_id == PID, ScriptEpisode.episode_no == 37
            )
        )).first()

        brief_text = sws.build_brief()
        system_prompt = sws.build_system_prompt(90, brief_text)
        hint = (e37.title, e37.logline) if e37 else ("终局反转", "")

        text, err = await sws.write_episode(
            s,
            model=MODEL,
            episode_no=37,
            total_episodes=40,
            target_duration_s=90,
            brief="为《兴义血流成河》创作第37集，现代市井麻将悬疑爽剧。",
            hint=hint,
            system_prompt=system_prompt,
        )
        if err or not text:
            print(f"\n❌ 生成失败: err={err!r}")
            return

        est = sws.estimate_seconds(text)
        chars = sws.count_dialogue_chars(text)
        target = sws.target_chars_for(90)
        char_hi = int(target * 1.20)
        print(f"生成结果: 台词={chars}字(目标{target}, 上限{char_hi})  估算={est}s(合格63~121)")

        # 落库填补缺正文
        res = await sws.persist_episode(
            s,
            owner_id=user.id,
            project_id=PID,
            text=text,
            episode_no=37,
            target_duration_s=90,
            logline=e37.logline if e37 else "",
        )
        print(f"persist_episode → ok={res['ok']}  error={res['error']!r}")
        if res["ok"]:
            ep = res["episode"]
            print(f"✅ 第{ep['episode_no']}集《{ep['title']}》已落库：{ep['scenes']}场 / {ep['beats']}拍")
        # 顺带把状态回读确认
        e37b = (await s.scalars(
            select(ScriptEpisode).where(
                ScriptEpisode.project_id == PID, ScriptEpisode.episode_no == 37
            )
        )).first()
        print(f"回读 status={e37b.status}  最终估算≈{est}s / 台词{chars}字")
        flag = "✅ 达标" if (63 <= est <= 121 and chars <= char_hi) else "⚠️ 仍偏长（模型不听话），但已有正文"
        print(flag)


asyncio.run(main())
