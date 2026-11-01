"""ULID 风格主键：时间有序 + 随机，CHAR(26)。零依赖实现。"""

from __future__ import annotations

import secrets
import time

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_TIME_LEN = 10
_RAND_LEN = 16
_MASK = 0x1F


def _encode(value: int, length: int) -> str:
    chars = ["0"] * length
    for i in range(length - 1, -1, -1):
        chars[i] = _CROCKFORD[value & _MASK]
        value >>= 5
    return "".join(chars)


def new_id() -> str:
    """26 位 ULID：10 位毫秒时间戳 + 16 位随机。"""
    ts = int(time.time() * 1000)
    rand = secrets.randbits(_RAND_LEN * 5)
    return _encode(ts, _TIME_LEN) + _encode(rand, _RAND_LEN)


def id_to_ms(ulid: str) -> int:
    """从 ULID 前 10 位取回毫秒时间戳（调试用）。"""
    value = 0
    for ch in ulid[:_TIME_LEN].upper():
        idx = _CROCKFORD.find(ch)
        if idx < 0:
            raise ValueError(f"非法 ULID: {ulid}")
        value = (value << 5) | idx
    return value
