"""密钥加解密：供应商 API Key 落库前必须加密。

用 AES-256-GCM（带认证标签），密钥来自 `.env` 的 `ENCRYPTION_KEY`。
这条 key 不能进 git、不能进日志；丢了就解不开库里所有供应商密钥，
但**不影响用户密码**（那是 argon2 单向哈希，本就不需要解密）。
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import settings
from app.errors import AppError

_NONCE_LEN = 12
_AAD = b"aidrama.provider.v1"


class DecryptError(AppError):
    code = "decrypt_failed"
    http_status = 500


def _master_key() -> bytes:
    """把 ENCRYPTION_KEY 归一成 32 字节。

    优先按 base64 解（正常情况就是 32 字节）；解不出或长度不对时，
    用 SHA-256 派生 —— 这样运维随手填一串随机字符串也不会崩。
    """
    raw = settings.encryption_key or ""
    try:
        padded = raw + "=" * (-len(raw) % 4)
        decoded = base64.urlsafe_b64decode(padded)
        if len(decoded) == 32:
            return decoded
    except (ValueError, TypeError):
        pass
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt(plain: str) -> str:
    if not plain:
        return ""
    nonce = os.urandom(_NONCE_LEN)
    cipher = AESGCM(_master_key())
    ct = cipher.encrypt(nonce, plain.encode("utf-8"), _AAD)
    return base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        blob = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except (ValueError, TypeError) as exc:
        raise DecryptError("密钥格式损坏，无法解析") from exc
    if len(blob) <= _NONCE_LEN:
        raise DecryptError("密钥内容不完整")
    try:
        plain = AESGCM(_master_key()).decrypt(blob[:_NONCE_LEN], blob[_NONCE_LEN:], _AAD)
    except Exception as exc:  # noqa: BLE001 - InvalidTag 等
        raise DecryptError(
            "密钥解密失败，通常是 ENCRYPTION_KEY 变更过",
            hint="重新在管理后台填一次供应商 Key 即可恢复",
        ) from exc
    return plain.decode("utf-8")


def mask(key: str) -> str:
    """只露尾 4 位，用于界面回显。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:3]}{'*' * 6}{key[-4:]}"
