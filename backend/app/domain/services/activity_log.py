"""项目运行日志：实时缓存、数据库持久化与历史记录回填。"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import session_scope
from app.domain.models.activity import ActivityEvent
from app.domain.models.generation import GenerationTask
from app.domain.models.skill import AgentMessage, AgentSession
from app.utils.ids import new_id

log = logging.getLogger(__name__)

_MAX = 500
_buffer: deque[dict[str, Any]] = deque(maxlen=_MAX)
_lock = threading.Lock()
_pending_writes: set[asyncio.Task[None]] = set()
project_id_var: ContextVar[str | None] = ContextVar("activity_project_id", default=None)


def _iso(value: datetime) -> str:
    """把数据库里的 naive UTC 转成浏览器可正确识别的 ISO 时间。"""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat(timespec="seconds")


async def _persist(entry: dict[str, Any]) -> None:
    project_id = entry.get("project_id")
    if not project_id:
        return
    created_at = datetime.fromisoformat(str(entry["ts"]))
    if created_at.tzinfo is not None:
        created_at = created_at.astimezone(timezone.utc).replace(tzinfo=None)
    async with session_scope() as session:
        session.add(
            ActivityEvent(
                id=entry["id"],
                project_id=project_id,
                category=entry["category"],
                action=entry["action"],
                detail=entry["detail"],
                status=entry["status"],
                meta_json=entry["meta"],
                created_at=created_at,
            )
        )


def _write_done(task: asyncio.Task[None]) -> None:
    _pending_writes.discard(task)
    try:
        task.result()
    except Exception:  # noqa: BLE001
        log.exception("运行日志持久化失败")


def _schedule_persist(entry: dict[str, Any]) -> None:
    if not entry.get("project_id"):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_persist(dict(entry)))
    _pending_writes.add(task)
    task.add_done_callback(_write_done)


def record(
    category: str,
    action: str,
    detail: str = "",
    *,
    status: str = "info",
    meta: dict[str, Any] | None = None,
    project_id: str | None = None,
) -> None:
    """记录一条事件，并异步落库；调用方无需等待日志 I/O。"""
    entry = {
        "id": new_id(),
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "category": category,
        "action": action,
        "detail": detail,
        "status": status,
        "project_id": project_id or project_id_var.get(),
        "meta": meta or {},
        "source": "live",
    }
    with _lock:
        _buffer.append(entry)
    _schedule_persist(entry)


def get_recent(limit: int = 120, project_id: str | None = None) -> list[dict[str, Any]]:
    """读取尚在当前进程内的实时事件。"""
    with _lock:
        items = list(_buffer)
    if project_id:
        items = [i for i in items if i.get("project_id") == project_id]
    return items[-max(1, min(limit, _MAX)) :]


async def get_persisted(
    session: AsyncSession, project_id: str, limit: int = 120
) -> list[dict[str, Any]]:
    rows = list(
        await session.scalars(
            select(ActivityEvent)
            .where(ActivityEvent.project_id == project_id)
            .order_by(ActivityEvent.created_at.desc())
            .limit(limit)
        )
    )
    return [
        {
            "id": event.id,
            "ts": _iso(event.created_at),
            "category": event.category,
            "action": event.action,
            "detail": event.detail,
            "status": event.status,
            "project_id": event.project_id,
            "meta": event.meta_json or {},
            "source": "event",
        }
        for event in reversed(rows)
    ]


def _compact(value: str, limit: int = 180) -> str:
    text = " ".join(value.split())
    return text if len(text) <= limit else f"{text[:limit]}…"


def _tool_names(raw: dict | list | None) -> list[str]:
    calls = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    names: list[str] = []
    for call in calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        name = function.get("name") if isinstance(function, dict) else call.get("name")
        if name:
            names.append(str(name))
    return names


def _tool_detail(message: AgentMessage) -> str:
    try:
        payload = json.loads(message.content)
    except (TypeError, ValueError):
        return _compact(message.content) or "工具执行完成"
    if not isinstance(payload, dict):
        return _compact(message.content) or "工具执行完成"
    if message.tool_status == "error" or payload.get("ok") is False:
        error = payload.get("error")
        if isinstance(error, dict):
            return _compact(str(error.get("message") or error.get("code") or "工具执行失败"))
        return _compact(str(error or payload.get("message") or "工具执行失败"))
    summary = payload.get("summary") or payload.get("message")
    return _compact(str(summary)) if summary else "工具执行完成，结果已写入项目"


async def get_domain_history(
    session: AsyncSession, project_id: str, limit: int = 120
) -> list[dict[str, Any]]:
    """用已有任务和智能体消息回填升级前的运行历史。"""
    task_rows = list(
        await session.scalars(
            select(GenerationTask)
            .where(GenerationTask.project_id == project_id)
            .order_by(GenerationTask.created_at.desc())
            .limit(limit)
        )
    )
    status_map = {
        "queued": ("已排队", "pending"),
        "submitted": ("已提交", "pending"),
        "running": ("生成中", "pending"),
        "succeeded": ("生成完成", "ok"),
        "failed": ("生成失败", "fail"),
        "cancelled": ("已取消", "info"),
    }
    items: list[dict[str, Any]] = []
    for task in task_rows:
        action, status = status_map.get(task.status, (task.status, "info"))
        bits = [task.model or task.provider]
        if task.progress:
            bits.append(f"进度 {task.progress}%")
        if task.error_message:
            bits.append(_compact(task.error_message, 100))
        elif task.status == "succeeded":
            bits.append(f"扣 {task.points_settled} 点")
        when = task.finished_at or task.updated_at or task.created_at
        items.append(
            {
                "id": f"task:{task.id}",
                "ts": _iso(when),
                "category": "video" if task.kind == "video" else "image",
                "action": action,
                "detail": " · ".join(bit for bit in bits if bit),
                "status": status,
                "project_id": project_id,
                "meta": {
                    "task_id": task.id,
                    "target_kind": task.target_kind,
                    "target_id": task.target_id,
                },
                "source": "task",
            }
        )

    message_rows = list(
        await session.scalars(
            select(AgentMessage)
            .join(AgentSession, AgentMessage.session_id == AgentSession.id)
            .where(
                AgentSession.project_id == project_id,
                AgentMessage.role.in_(("assistant", "tool")),
            )
            .order_by(AgentMessage.created_at.desc())
            .limit(limit)
        )
    )
    for message in message_rows:
        if message.role == "tool":
            action = f"工具 · {message.tool_name or '执行'}"
            detail = _tool_detail(message)
            status = "fail" if message.tool_status == "error" else "ok"
        else:
            names = _tool_names(message.tool_calls_json)
            action = "智能体调用工具" if names else "智能体回复"
            detail = f"准备执行：{'、'.join(names)}" if names else _compact(message.content)
            failed_words = ("出错", "失败", "超时", "错误")
            status = "fail" if any(word in message.content[:120] for word in failed_words) else "ok"
        items.append(
            {
                "id": f"message:{message.id}",
                "ts": _iso(message.created_at),
                "category": "llm",
                "action": action,
                "detail": detail or "智能体已完成本轮处理",
                "status": status,
                "project_id": project_id,
                "meta": {
                    "session_id": message.session_id,
                    "message_id": message.id,
                    "tool_name": message.tool_name,
                },
                "source": "agent",
            }
        )
    return sorted(items, key=lambda item: (item["ts"], item["id"]))[-limit:]


def merge_recent(
    *groups: list[dict[str, Any]], limit: int = 120
) -> list[dict[str, Any]]:
    """合并历史、持久化事件和实时事件，同一事件只显示一次。"""
    by_id: dict[str, dict[str, Any]] = {}
    for group in groups:
        for item in group:
            by_id[str(item.get("id") or new_id())] = item
    return sorted(by_id.values(), key=lambda item: (item["ts"], item["id"]))[-limit:]
