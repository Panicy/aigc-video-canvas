"""Agent 对话接口（SSE 流式）。

两个刻意的做法：

1. **流式期间用独立 session**。请求的 session 会在响应结束后才释放，
   而 Agent 一轮可能跑几分钟，长事务会拖死连接池。
2. **心跳兜底**。出图要等 90 秒、出视频只提交不等，但工具链中间可能长时间
   没有事件。每 10 秒发一个 SSE 注释行，防止代理把连接判死。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.db.session import session_scope
from app.deps import CurrentUser, SessionDep
from app.domain.models.user import AppUser
from app.domain.services import activity_log, agent_service, project_service
from app.errors import AppError, NotFound, ValidationError
from app.logging import get_logger

router = APIRouter(tags=["agent"])
log = get_logger(__name__)

HEARTBEAT_S = 10
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _sse(event: dict[str, Any] | None) -> str:
    if event is None:
        return ": ping\n\n"
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


async def _with_heartbeat(
    gen: AsyncIterator[dict[str, Any]], interval: int = HEARTBEAT_S
) -> AsyncIterator[str]:
    """把事件流转成 SSE 文本，空闲时插心跳。"""
    queue: asyncio.Queue[tuple[str, dict[str, Any] | None]] = asyncio.Queue()

    async def pump() -> None:
        try:
            async for item in gen:
                await queue.put(("event", item))
        except AppError as exc:
            await queue.put(
                (
                    "event",
                    {
                        "type": "error",
                        "code": exc.code,
                        "message": exc.message,
                        "hint": exc.hint,
                    },
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("Agent 流异常")
            await queue.put(
                ("event", {"type": "error", "code": "agent_error", "message": str(exc)})
            )
        finally:
            await queue.put(("end", None))

    task = asyncio.create_task(pump())
    try:
        while True:
            try:
                kind, item = await asyncio.wait_for(queue.get(), timeout=interval)
            except TimeoutError:
                yield _sse(None)
                continue
            if kind == "end":
                break
            yield _sse(item)
    finally:
        if not task.done():
            task.cancel()
        yield "data: [DONE]\n\n"


@router.post("/projects/{project_id}/agent/sessions", status_code=201)
async def create_session(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(default={})
) -> dict[str, Any]:
    requested_model = str(payload.get("model") or "").strip() or None
    await agent_service._client_for(session, requested_model)
    row = await agent_service.create_session(
        session,
        user,
        project_id,
        title=str(payload.get("title") or ""),
        model=requested_model,
    )
    return {
        "id": row.id,
        "project_id": row.project_id,
        "title": row.title,
        "model": row.model,
        "created_at": row.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/agent/sessions")
async def list_sessions(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    await project_service.get_project(session, user.id, project_id)
    rows = await agent_service.list_sessions(session, user, project_id)
    return {
        "total": len(rows),
        "items": [
            {
                "id": r.id,
                "title": r.title,
                "model": r.model,
                "message_count": r.message_count,
                "total_tokens": r.total_tokens,
                "last_active_at": r.last_active_at.isoformat() if r.last_active_at else None,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.get("/agent/sessions/{session_id}")
async def get_session(session_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    row = await agent_service.get_owned_session(session, user, session_id)
    msgs = await agent_service.list_messages(session, session_id)
    return {
        "session": {
            "id": row.id,
            "project_id": row.project_id,
            "title": row.title,
            "model": row.model,
            "message_count": row.message_count,
            "total_tokens": row.total_tokens,
        },
        "messages": [agent_service.message_out(m) for m in msgs],
    }


@router.delete("/agent/sessions/{session_id}", status_code=204)
async def delete_session(session_id: str, user: CurrentUser, session: SessionDep) -> None:
    row = await agent_service.get_owned_session(session, user, session_id)
    await session.delete(row)
    await session.commit()


@router.patch("/agent/sessions/{session_id}/model")
async def switch_model(
    session_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """切换会话的大脑模型。"""
    from app.domain import catalog

    model = str(payload.get("model") or "").strip()
    if not model:
        raise ValidationError("model 不能为空")
    # 同时校验模型目录、供应商启用状态和 Key，成功后才切换会话。
    catalog.resolve_llm_model(model)
    await agent_service._client_for(session, model)
    row = await agent_service.get_owned_session(session, user, session_id)
    previous_model = row.model
    row.model = model
    await session.commit()
    await session.refresh(row)
    activity_log.record(
        "llm",
        "大脑模型已切换",
        f"{previous_model or '默认模型'} → {row.model}",
        status="ok",
        project_id=row.project_id,
        meta={
            "session_id": row.id,
            "previous_model": previous_model,
            "model": row.model,
        },
    )
    return {"id": row.id, "model": row.model}


@router.post("/agent/sessions/{session_id}/chat")
async def chat(
    session_id: str,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> StreamingResponse:
    text = str(payload.get("message") or "").strip()
    if not text:
        raise ValidationError("message 不能为空")
    # 用户在画布上打开智能体时会把当前画布带过来；没有就后端按项目第一张解析
    canvas_id = str(payload.get("canvas_id") or "").strip() or None
    # 用户在界面上选的出图 / 视频模型：智能体调 run_image / run_video 时用它们
    image_model = str(payload.get("image_model") or "").strip() or None
    video_model = str(payload.get("video_model") or "").strip() or None

    # 先校验一次归属，避免把"会话不存在"的错误塞进 SSE 流里
    owned = await agent_service.get_owned_session(session, user, session_id)
    user_id = user.id
    project_id = owned.project_id

    async def gen() -> AsyncIterator[dict[str, Any]]:
        from app.domain.services import activity_log

        activity_token = activity_log.project_id_var.set(project_id)
        # 独立 session：这条流可能跑几分钟
        try:
            async with session_scope() as s:
                fresh = await s.scalar(select(AppUser).where(AppUser.id == user_id))
                if fresh is None:
                    raise NotFound("用户不存在")
                async for event in agent_service.chat_stream(
                    s, fresh, session_id, text, canvas_id, image_model, video_model
                ):
                    if await request.is_disconnected():
                        log.info("客户端断开，停止生成 session=%s", session_id)
                        return
                    yield event
        finally:
            activity_log.project_id_var.reset(activity_token)

    return StreamingResponse(
        _with_heartbeat(gen()), media_type="text/event-stream", headers=SSE_HEADERS
    )


@router.get("/agent/preview-context")
async def preview_context(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """预览装配后的 system prompt 与预算。调 prompt 时用它看真实效果，不用先花一次调用。"""
    from app.agent.tools import tool_specs
    from app.domain.services import skill_service
    from app.skills.disclosure import assemble

    project = await project_service.get_project(session, user.id, project_id)
    bundles = await skill_service.bundles_for_project(session, project_id)
    specs = tool_specs()
    text, stats = assemble(
        {
            "id": project.id,
            "name": project.name,
            "status": project.status,
            "target_duration_s": project.target_duration_s,
            "locks": project.locks_json or {},
        },
        bundles,
        [s["function"]["name"] for s in specs],
    )
    return {
        "system_prompt": text,
        "stats": stats,
        "tools": [{"name": s["function"]["name"], "description": s["function"]["description"]} for s in specs],
    }
