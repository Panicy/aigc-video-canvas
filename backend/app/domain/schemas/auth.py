"""认证相关出入参。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=64)

    @field_validator("password")
    @classmethod
    def _pwd_strength(cls, v: str) -> str:
        if v.isdigit() or v.isalpha():
            raise ValueError("密码需同时包含字母和数字")
        return v


class LoginIn(BaseModel):
    # 登录标识：注册仍要求邮箱，但登录放开成任意账号名（如内置 admin）
    email: str = Field(min_length=1, max_length=190)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=16)


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str
    role: str
    created_at: datetime

    model_config = {"from_attributes": True}


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class PatOut(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime | None = None

    model_config = {"from_attributes": True}


class PatCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scopes: list[str] = Field(default_factory=lambda: ["read", "write"])
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class PatCreatedOut(BaseModel):
    """只在创建时返回一次明文令牌。"""

    id: str
    name: str
    token: str
    scopes: list[str]
