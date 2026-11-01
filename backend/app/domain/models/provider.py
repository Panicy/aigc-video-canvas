"""供应商配置：管理员在界面里填 key，落库加密，不重启生效。

优先级：库里的配置 > `.env`。这样运维先在 .env 里填个能跑的，
后续换 key 只需在管理后台点一下，不用登机器改文件。
"""

from __future__ import annotations

from sqlalchemy import Boolean, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class ProviderConfig(Base, IdMixin, TimestampMixin):
    __tablename__ = "provider_config"

    # xibapi / compshare / mock
    provider: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(96), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="image")

    base_url: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    # AES-256-GCM 密文，永不出现在接口响应里
    api_key_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 尾号提示，供界面确认"现在用的是哪把 key"
    api_key_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    updated_by: Mapped[str | None] = mapped_column(String(26), nullable=True)

    __table_args__ = (Index("ix_provider_enabled", "enabled"),)
