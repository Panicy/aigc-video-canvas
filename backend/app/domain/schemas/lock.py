"""锁相关出入参。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LocksIn(BaseModel):
    locks: dict[str, str] = Field(
        default_factory=dict,
        description="锁 key → 取值。key 见 GET /projects/{id}/locks 的 definitions",
    )
    target_duration_s: int | None = Field(
        default=None, ge=0, le=7200, description="同时更新目标成片时长（可选）"
    )


class LockStateOut(BaseModel):
    project_id: str
    project_status: str
    lock_version: int
    locks_locked_at: str | None
    locks: dict[str, Any]
    is_multi_segment: bool
    segment_max_seconds: int | None
    target_duration_s: int
    required: list[str]
    missing: list[str]
    ready: bool
    definitions: list[dict[str, Any]]


class RuleCoreOut(BaseModel):
    """平台级规则内核（七道前置锁定义 + 单段上限 + 模型标签）。

    不绑定项目，供全局「规则内核」页展示，让规则定义从单个项目概览里独立出来。
    """

    definitions: list[dict[str, Any]]
    segment_max_seconds: dict[str, int]
    model_labels: dict[str, str]
