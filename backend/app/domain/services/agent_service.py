"""Agent 服务：会话、上下文装配、多轮工具调用。

一次 chat 的完整链条：
    落用户消息 → 装配 system（含技能地图）→ 取历史 → 流式请求
    → 若返回 tool_calls 则逐个执行、落库、回灌 → 再来一轮
    → 没有 tool_calls 则结束

**历史消息必须保持 assistant(tool_calls) 与 tool 的配对**，
否则 OpenAI 协议会直接 400。所以裁剪历史时以「配对完整」为边界。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import LLMClient, ToolCall
from app.agent.tools import AgentToolbox, tool_specs
from app.config import settings
from app.db.base import utcnow
from app.domain.models.skill import AgentMessage, AgentSession
from app.domain.models.user import AppUser
from app.domain.services import project_service, provider_service, skill_service
from app.errors import AppError, NotFound, ValidationError
from app.logging import get_logger
from app.skills.disclosure import assemble

log = get_logger(__name__)

# 历史轮次上限。技能地图已占不少预算，历史不宜再长
HISTORY_MESSAGES = 24
TOOL_CONTENT_LIMIT = 4000


# ---------------- 会话 ----------------


async def create_session(
    session: AsyncSession,
    user: AppUser,
    project_id: str,
    *,
    title: str = "",
    model: str | None = None,
) -> AgentSession:
    await project_service.get_project(session, user.id, project_id)
    row = AgentSession(
        project_id=project_id,
        owner_id=user.id,
        title=(title or "新对话")[:160],
        model=model or settings.llm_model,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def list_sessions(
    session: AsyncSession, user: AppUser, project_id: str, *, limit: int = 30
) -> list[AgentSession]:
    return list(
        await session.scalars(
            select(AgentSession)
            .where(AgentSession.project_id == project_id, AgentSession.owner_id == user.id)
            .order_by(AgentSession.created_at.desc())
            .limit(limit)
        )
    )


async def get_owned_session(
    session: AsyncSession, user: AppUser, session_id: str
) -> AgentSession:
    row = await session.get(AgentSession, session_id)
    if row is None or row.owner_id != user.id:
        raise NotFound("会话不存在", detail={"session_id": session_id})
    return row


async def list_messages(
    session: AsyncSession, session_id: str, *, limit: int = 200
) -> list[AgentMessage]:
    return list(
        await session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at)
            .limit(limit)
        )
    )


def message_out(m: AgentMessage) -> dict[str, Any]:
    # 历史回看时前端也要显示"一句话结果"，不能让它自己去解析 tool 的原始 JSON
    summary = None
    if m.role == "tool" and m.content:
        try:
            summary = _tool_summary(m.tool_name or "", json.loads(m.content))
        except (json.JSONDecodeError, TypeError):
            summary = (m.content or "")[:120]
    return {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "summary": summary,
        "tool_calls": m.tool_calls_json,
        "tool_name": m.tool_name,
        "tool_call_id": m.tool_call_id,
        "tool_status": m.tool_status,
        "tokens": m.tokens,
        "loaded_files": m.loaded_files,
        "created_at": m.created_at.isoformat(),
    }


async def _append(
    session: AsyncSession,
    session_id: str,
    *,
    role: str,
    content: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    tool_call_id: str | None = None,
    tool_name: str | None = None,
    tool_status: str | None = None,
    tokens: int = 0,
    loaded_files: list[str] | None = None,
) -> AgentMessage:
    row = AgentMessage(
        session_id=session_id,
        role=role,
        content=content,
        tool_calls_json=tool_calls,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        tool_status=tool_status,
        tokens=tokens,
        loaded_files=loaded_files,
    )
    session.add(row)
    await session.flush()
    return row


# ---------------- 历史重建 ----------------


def rebuild_history(rows: list[AgentMessage], *, limit: int = HISTORY_MESSAGES) -> list[dict[str, Any]]:
    """DB 行 → OpenAI messages。裁剪时保证 assistant/tool 配对完整。"""
    trimmed = rows[-limit:] if len(rows) > limit else rows
    # 若开头是 tool，说明它的 assistant 调用被裁掉了，继续往后裁
    while trimmed and trimmed[0].role == "tool":
        trimmed = trimmed[1:]

    out: list[dict[str, Any]] = []
    for m in trimmed:
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
        elif m.role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": m.content or ""}
            if m.tool_calls_json:
                item["tool_calls"] = m.tool_calls_json
            out.append(item)
        elif m.role == "tool":
            content = m.content
            if len(content) > TOOL_CONTENT_LIMIT:
                content = content[:TOOL_CONTENT_LIMIT] + "…（已截断）"
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": m.tool_call_id or "",
                    "name": m.tool_name or "",
                    "content": content,
                }
            )
    return out


def _tool_summary(name: str, payload: dict[str, Any]) -> str:
    """给前端的一行摘要。比整块 JSON 好读。"""
    if not payload.get("ok", True):
        err = payload.get("error") or {}
        return f"失败：{err.get('message', '未知错误')}"
    if name == "run_image":
        if payload.get("status") == "succeeded":
            return f"出图完成 · 扣 {payload.get('points_estimated')} 点"
        return f"图片{payload.get('status')}"
    if name == "run_video":
        return f"已提交视频 {payload.get('duration')}s·{payload.get('resolution')}"
    if name == "upsert_episode":
        ep = payload.get("episode") or {}
        return f"第{ep.get('episode_no')}集 · {ep.get('scenes')} 场 {ep.get('beats')} 节拍"
    if name == "upsert_segment":
        seg = payload.get("segment") or {}
        return f"段{seg.get('segment_no')} · {seg.get('shots')} 镜 · {payload.get('qc_status')}"
    if name == "design_storyboard_scene":
        return (
            f"{payload.get('segments', 0)} 段 / {payload.get('shots', 0)} 镜 · "
            f"节拍{'全覆盖' if payload.get('coverage_ready') else '待检查'}"
        )
    if name == "get_camera_enums":
        return (
            f"{len(payload.get('shot_size') or [])} 景别 / "
            f"{len(payload.get('camera_view') or [])} 视角 / "
            f"{len(payload.get('camera_move') or [])} 运镜"
        )
    if name == "run_qc":
        n = len(payload.get("issues") or [])
        return f"{payload.get('qc_status')} · {n} 条问题"
    if name == "compile_seven_seg":
        return f"{payload.get('chars')} 字符 · {payload.get('qc_status')}"
    if name == "get_beat_coverage":
        miss = payload.get("missing") or payload.get("uncovered") or []
        return f"缺 {len(miss)} 个节拍" if miss else "节拍全覆盖"
    if name in ("read_skill_file", "search_skill"):
        return f"{payload.get('chars') or payload.get('hits')} {'字' if name == 'read_skill_file' else '处命中'}"
    if name == "list_segments":
        return f"{payload.get('total_segments')} 段 / {payload.get('total_shots')} 镜"
    if name == "list_episodes":
        return f"{payload.get('total')} 集"
    if name == "get_project":
        p = payload.get("project") or {}
        return f"{p.get('name')} · {p.get('status')}"
    if name == "get_task":
        return str((payload.get("task") or {}).get("status") or "ok")
    if name in ("list_skills",):
        return f"{payload.get('total')} 个技能"
    if name == "set_shot_camera":
        return f"已改机位 · {payload.get('qc_status') or ''}".strip(" ·")
    if name == "apply_canvas_ops":
        bits = []
        if payload.get("added"):
            bits.append(f"+{len(payload['added'])} 节点")
        if payload.get("updated"):
            bits.append(f"改 {len(payload['updated'])}")
        if payload.get("deleted"):
            bits.append(f"-{len(payload['deleted'])}")
        if payload.get("edges_added"):
            bits.append(f"+{payload['edges_added']} 连线")
        head = "，".join(bits) or "无变化"
        return f"{head} · v{payload.get('revision')}"
    if name == "get_canvas":
        return f"{payload.get('node_count')} 节点 / {payload.get('edge_count')} 连线 · v{payload.get('revision')}"
    if name in ("list_canvases",):
        return f"{payload.get('total')} 张画布"
    if name == "ensure_canvas":
        return f"{'新建' if payload.get('created') else '已有'} · {payload.get('name')}"
    return "ok"


# ---------------- 主循环 ----------------


async def _client_for(session: AsyncSession, model: str | None) -> LLMClient:
    # 模型名决定供应商。禁止把未知模型静默回落到默认模型：用户明明选了
    # DeepSeek，后台却偷偷跑 Spark，会让“切换模型”看起来完全不生效。
    from app.domain import catalog

    resolved_model = (model or settings.llm_model).strip()
    llm_info = catalog.resolve_llm_model(resolved_model)
    provider = str(llm_info["provider"])
    provider_state = next(
        (item for item in await provider_service.list_providers(session) if item["provider"] == provider),
        None,
    )
    if provider_state is not None and not provider_state.get("enabled", True):
        raise AppError(
            f"{provider_state.get('label') or provider} 已停用",
            code="llm_provider_disabled",
            http_status=503,
            hint="到管理后台启用该供应商，或切换其他已配置的大脑模型",
        )
    key = await provider_service.get_api_key(session, provider)
    if not key:
        raise AppError(
            "还没配置 LLM Key，Agent 无法启动",
            code="llm_not_configured",
            http_status=503,
            hint=f"到「管理后台 → 供应商 → {provider}」填入 Key（OpenAI 兼容协议即可）",
        )
    base = await provider_service.get_base_url(session, provider)
    if not base:
        raise AppError(
            f"{provider} 没有配置 base_url",
            code="llm_base_url_missing",
            http_status=503,
            hint="到管理后台填写该供应商的 OpenAI 兼容接口地址",
        )
    return LLMClient(
        base_url=base,
        api_key=key,
        model=resolved_model,
        timeout_s=settings.llm_timeout_s,
    )


async def chat_stream(
    session: AsyncSession,
    user: AppUser,
    session_id: str,
    text: str,
    canvas_id: str | None = None,
    image_model: str | None = None,
    video_model: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """执行一轮对话，产出 SSE 事件。调用方负责包装成 SSE。"""
    from app.domain.services import activity_log

    text = (text or "").strip()
    if not text:
        raise ValidationError("消息不能为空")

    convo = await get_owned_session(session, user, session_id)
    project = await project_service.get_project(session, user.id, convo.project_id)
    # chat_stream 既会被 SSE 路由调用，也会被场次拆镜工作流直接调用。
    # 在这里绑定项目，所有推理、读技能和工具事件才能进入对应项目的运行日志栏。
    activity_log.project_id_var.set(project.id)

    bundles = await skill_service.bundles_for_project(session, project.id)
    toolbox = AgentToolbox(
        session,
        user,
        project.id,
        bundles,
        canvas_id=canvas_id,
        image_model=image_model,
        video_model=video_model,
    )
    specs = tool_specs()
    tool_names = [s["function"]["name"] for s in specs]

    system_text, stats = assemble(
        {
            "id": project.id,
            "name": project.name,
            "status": project.status,
            "target_duration_s": project.target_duration_s,
            "locks": project.locks_json or {},
        },
        bundles,
        tool_names,
    )

    # 落用户消息
    await _append(session, session_id, role="user", content=text)
    convo.message_count += 1
    convo.last_active_at = utcnow()
    if convo.title == "新对话" and len(text) <= 40:
        convo.title = text
    await session.commit()

    history = await list_messages(session, session_id)

    model_name = convo.model or settings.llm_model
    activity_log.record(
        "llm",
        "智能体开始",
        f"《{project.name}》 · 指令 {len(text)} 字 · {len(bundles)} 个技能 · {len(specs)} 个工具",
        status="pending",
        meta={
            "session_id": session_id,
            "model": model_name,
            "request_chars": len(text),
            "request_preview": text[:500],
            "history_messages": len(history),
            "skills": [b.name for b in bundles],
            "available_tools": len(specs),
            "context": stats,
        },
    )

    yield {
        "type": "start",
        "session_id": session_id,
        "model": model_name,
        "skills": [b.name for b in bundles],
        "context": stats,
    }

    if not bundles:
        yield {
            "type": "notice",
            "level": "warn",
            "message": "该项目还没有绑定任何技能，Agent 只能凭通用常识工作。到「管理 → 技能」绑定 short-drama-director 后再试。",
        }

    client = await _client_for(session, convo.model)

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_text},
        *rebuild_history(history),
    ]

    tool_calls_total = 0
    usage_total: dict[str, Any] = {}
    final_text_parts: list[str] = []

    for round_no in range(1, settings.agent_max_tool_rounds + 1):
        yield {"type": "round", "n": round_no}

        activity_log.record(
            "llm",
            f"推理 · 第 {round_no} 轮",
            f"送入 {len(messages)} 条消息 · 已调用 {tool_calls_total} 个工具",
            status="pending",
            meta={
                "session_id": session_id,
                "model": model_name,
                "round": round_no,
                "message_count": len(messages),
                "tool_calls_so_far": tool_calls_total,
            },
        )

        buf: list[str] = []
        calls: list[ToolCall] = []
        try:
            async for ev in client.stream(messages, specs):
                if ev.kind == "text":
                    buf.append(ev.text)
                    yield {"type": "text", "delta": ev.text}
                elif ev.kind == "tool_call":
                    calls = ev.tool_calls
                elif ev.kind == "usage":
                    for k, v in ev.usage.items():
                        if isinstance(v, (int, float)):
                            usage_total[k] = usage_total.get(k, 0) + v
        except AppError as exc:
            activity_log.record(
                "llm",
                "智能体中断",
                exc.message,
                status="fail",
                meta={
                    "session_id": session_id,
                    "model": model_name,
                    "round": round_no,
                    "error_code": exc.code,
                    "hint": exc.hint,
                },
            )
            await _append(
                session,
                session_id,
                role="assistant",
                content=f"（出错了，本轮中断）{exc.message}",
            )
            await session.commit()
            yield {"type": "error", "code": exc.code, "message": exc.message, "hint": exc.hint}
            return

        content = "".join(buf)
        if content:
            final_text_parts.append(content)

        if not calls:
            await _append(
                session,
                session_id,
                role="assistant",
                content=content,
                tokens=int(usage_total.get("completion_tokens", 0)),
                loaded_files=toolbox.loaded_files or None,
            )
            convo.message_count += 1
            convo.total_tokens += int(usage_total.get("total_tokens", 0))
            convo.last_active_at = utcnow()
            await session.commit()
            activity_log.record(
                "llm",
                "智能体完成",
                f"{round_no} 轮 · {tool_calls_total} 个工具 · 回复 {len(content)} 字",
                status="ok",
                meta={
                    "session_id": session_id,
                    "model": model_name,
                    "rounds": round_no,
                    "tool_calls": tool_calls_total,
                    "response_chars": len(content),
                    "response_preview": content[:800],
                    "usage": usage_total,
                    "loaded_files": toolbox.loaded_files,
                },
            )
            yield {
                "type": "done",
                "content": content,
                "rounds": round_no,
                "tool_calls": tool_calls_total,
                "usage": usage_total,
                "loaded_files": toolbox.loaded_files,
            }
            return

        # 有工具调用：先落 assistant（含 tool_calls），再逐个执行
        assistant_row = await _append(
            session,
            session_id,
            role="assistant",
            content=content,
            tool_calls=[c.to_message() for c in calls],
        )
        await session.commit()

        messages.append(
            {
                "role": "assistant",
                "content": content,
                "tool_calls": [c.to_message() for c in calls],
            }
        )

        activity_log.record(
            "llm",
            f"规划工具 · 第 {round_no} 轮",
            "、".join(call.name for call in calls),
            status="info",
            meta={
                "session_id": session_id,
                "model": model_name,
                "round": round_no,
                "tool_count": len(calls),
                "tools": [
                    {
                        "name": call.name,
                        "arguments": json.dumps(
                            call.parsed_args(), ensure_ascii=False, default=str
                        )[:1200],
                    }
                    for call in calls
                ],
            },
        )

        for call in calls:
            tool_calls_total += 1
            args = call.parsed_args()
            yield {
                "type": "tool_start",
                "call_id": call.id,
                "name": call.name,
                "args": args,
            }

            tool_started = time.monotonic()
            activity_log.record(
                "llm",
                f"工具开始 · {call.name}",
                json.dumps(args, ensure_ascii=False, default=str)[:240] or "无参数",
                status="pending",
                meta={
                    "session_id": session_id,
                    "round": round_no,
                    "tool_call_id": call.id,
                    "tool_name": call.name,
                    "arguments": json.dumps(args, ensure_ascii=False, default=str)[:1600],
                },
            )
            result = await toolbox.call(call.name, args)
            tool_elapsed = time.monotonic() - tool_started
            ok = bool(result.get("ok", True))
            summary = _tool_summary(call.name, result)
            payload_text = json.dumps(result, ensure_ascii=False, default=str)

            activity_log.record(
                "llm",
                f"工具{'完成' if ok else '失败'} · {call.name}",
                f"{summary} · {tool_elapsed:.1f}s",
                status="ok" if ok else "fail",
                meta={
                    "session_id": session_id,
                    "round": round_no,
                    "tool_call_id": call.id,
                    "tool_name": call.name,
                    "duration_s": round(tool_elapsed, 2),
                    "result_preview": payload_text[:2000],
                },
            )

            await _append(
                session,
                session_id,
                role="tool",
                content=payload_text,
                tool_call_id=call.id,
                tool_name=call.name,
                tool_status="ok" if ok else "error",
            )
            convo.message_count += 1
            await session.commit()

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "content": payload_text[:TOOL_CONTENT_LIMIT],
                }
            )
            yield {
                "type": "tool_end",
                "call_id": call.id,
                "name": call.name,
                "ok": ok,
                "summary": summary,
                # 画布类工具跑完后端要通知前端静默重载，否则用户得手动刷新才看见节点
                "canvas_changed": bool(ok and toolbox.canvas_changed and call.name.startswith(("apply_canvas_ops", "ensure_canvas"))),
                # 剧本类工具同理：不通知的话，智能体改了库、剧本页还显示旧大纲/旧正文
                "script_changed": bool(
                    ok
                    and toolbox.script_changed
                    and call.name
                    in (
                        "write_outline",
                        "clear_outline",
                        "delete_episodes",
                        "upsert_episode",
                        "save_script",
                        "produce_episode",
                    )
                ),
                "storyboard_changed": bool(
                    ok
                    and toolbox.storyboard_changed
                    and call.name in ("design_storyboard_scene", "upsert_segment")
                ),
                "result": result if len(payload_text) < 6000 else {"ok": ok, "summary": summary},
            }

        _ = assistant_row  # 仅为可读性保留

    # 轮次耗尽：强制收口，别让用户对着空白等
    tail = (
        "工具调用已达单轮上限（"
        f"{settings.agent_max_tool_rounds} 轮），先停在这里。"
        "已完成的写入都已落库；要继续就说「继续」。"
    )
    await _append(session, session_id, role="assistant", content=tail)
    await session.commit()
    activity_log.record(
        "llm",
        "智能体暂停",
        tail,
        status="info",
        meta={
            "session_id": session_id,
            "model": model_name,
            "rounds": settings.agent_max_tool_rounds,
            "tool_calls": tool_calls_total,
            "usage": usage_total,
        },
    )
    yield {"type": "done", "content": tail, "rounds": settings.agent_max_tool_rounds, "tool_calls": tool_calls_total, "usage": usage_total, "truncated": True}
