"""诊断 v4：专门找「自动出剧本」会话，打印它所有 assistant 消息（找第37集失败原因）。"""

import asyncio
import sys

sys.path.insert(0, ".")

from sqlalchemy import select

from app.db.session import session_scope
from app.domain.models.skill import AgentMessage, AgentSession

PID = "01M67ZBJ691XN0AW14J0SA8KZB"


async def main():
    async with session_scope() as s:
        sessions = (await s.scalars(
            select(AgentSession)
            .where(AgentSession.project_id == PID, AgentSession.title.like("%自动出剧本%"))
            .order_by(AgentSession.created_at.desc())
        )).all()
        print(f"=== 「自动出剧本」会话数: {len(sessions)} ===")
        for sess in sessions:
            print(f"\n##### 会话 {sess.id}  created={str(sess.created_at)[:19]}  status={sess.status} #####")
            msgs = (await s.scalars(
                select(AgentMessage)
                .where(AgentMessage.session_id == sess.id, AgentMessage.role == "assistant")
                .order_by(AgentMessage.created_at)
            )).all()
            print(f"  assistant 消息数: {len(msgs)}")
            for m in msgs:
                c = (m.content or "").strip()
                print(f"  --- msg {m.id} ---")
                print(c[:600])
                print()


asyncio.run(main())
