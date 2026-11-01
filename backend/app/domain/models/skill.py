"""技能包：兼容 WorkBuddy 的 SKILL.md 格式（YAML frontmatter + Markdown 正文）。

设计要点：
- 磁盘上真有一份拷贝（`data/skills/<name>/`），不是只存路径。
  因为技能可能来自上传的 zip 或远端 URL，必须落地才算"装好"。
- `manifest_json` 存 frontmatter 全量 + 文件索引，装机时算一次，
  Agent 装配上下文时直接读索引，避免每次扫盘。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    CHAR,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class Skill(Base, IdMixin, TimestampMixin):
    __tablename__ = "skill"

    # frontmatter.name，全局唯一（同名视为同一技能的升级）
    name: Mapped[str] = mapped_column(String(96), nullable=False, unique=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="0.0.0")
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # local_dir / zip / url —— 装机来源，排障时要知道它从哪来
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="local_dir")
    source_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # 相对 storage_root 的目录，如 skills/short-drama-director
    root_rel: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    # {frontmatter:{...}, files:[{path,size,sha256}], stats:{...}}
    manifest_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # SKILL.md 正文的 sha256，用来判断"同内容重复安装"
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    installed_by: Mapped[str | None] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (Index("ix_skill_enabled", "enabled"),)


class ProjectSkill(Base, IdMixin, TimestampMixin):
    """项目 ↔ 技能绑定。只有绑定的技能才会进该项目的 Agent 上下文。"""

    __tablename__ = "project_skill"

    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("skill.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 数值小的先进上下文，用于给技能排优先级（总控排最前）
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    bound_by: Mapped[str | None] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("project_id", "skill_id", name="uq_project_skill"),
        Index("ix_project_skill_project", "project_id"),
    )


class AgentSession(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_session"

    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="新对话")
    model: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # active / archived
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")

    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    __table_args__ = (
        Index("ix_agent_session_project", "project_id", "created_at"),
        Index("ix_agent_session_owner", "owner_id"),
    )


class AgentMessage(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_message"

    session_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("agent_session.id", ondelete="CASCADE"), nullable=False
    )
    # user / assistant / tool / system
    role: Mapped[str] = mapped_column(String(12), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # assistant 轮次的工具调用：[{id,name,args}]
    tool_calls_json: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    # tool 轮次对应的调用 ID 与工具名
    tool_call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ok / error —— 工具执行结果，前端据此标红
    tool_status: Mapped[str | None] = mapped_column(String(12), nullable=True)

    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 本轮加载了哪些技能文件，便于复盘"它到底看了什么"
    loaded_files: Mapped[list | None] = mapped_column(JSON, nullable=True)

    __table_args__ = (Index("ix_agent_message_session", "session_id", "created_at"),)
