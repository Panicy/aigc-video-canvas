"""密码哈希、JWT、不透明令牌。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.config import settings
from app.errors import Unauthorized

_hasher = PasswordHasher()


def hash_password(raw: str) -> str:
    return _hasher.hash(raw)


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, raw)
    except (VerifyMismatchError, ValueError):
        return False


def create_access_token(user_id: str, role: str) -> tuple[str, int]:
    """返回 (token, 过期秒数)。"""
    ttl = timedelta(minutes=settings.access_token_ttl_min)
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
        "typ": "access",
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, int(ttl.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.ExpiredSignatureError as exc:
        raise Unauthorized("登录已过期，请重新登录", code="token_expired") from exc
    except jwt.PyJWTError as exc:
        raise Unauthorized("无效的访问令牌", code="invalid_token") from exc
    if payload.get("typ") != "access":
        raise Unauthorized("令牌类型不正确", code="invalid_token")
    return payload


def new_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_pat() -> tuple[str, str, str]:
    """返回 (明文令牌, sha256 哈希, 展示前缀)。"""
    body = secrets.token_urlsafe(32)
    plain = f"adp_{body}"
    return plain, hash_token(plain), plain[:12]
