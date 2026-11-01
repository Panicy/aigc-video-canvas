"""用户、刷新令牌、个人访问令牌（PAT）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, CHAR, Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin


class AppUser(Base, IdMixin, TimestampMixin):
    __tablename__ = "app_user"

    email: Mapped[str] = mapped_column(String(190), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="creator")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    pats: Mapped[list[UserPat]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class RefreshToken(Base, IdMixin):
    """服务端存储的刷新令牌：轮换 + 复用检测。"""

    __tablename__ = "refresh_token"

    user_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(3), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    replaced_by: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)
    user_agent: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(3), nullable=False)

    user: Mapped[AppUser] = relationship(back_populates="refresh_tokens")

    __table_args__ = (Index("ix_refresh_token_user", "user_id"),)


class UserPat(Base, IdMixin, TimestampMixin):
    """个人访问令牌：供 WorkBuddy 连接器 / CLI 以用户身份调用，继承其积分与权限。"""

    __tablename__ = "app_user_pat"

    user_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    # 明文前缀，便于列表里区分（不泄露完整令牌）
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    user: Mapped[AppUser] = relationship(back_populates="pats")

    __table_args__ = (Index("ix_pat_user", "user_id"),)
