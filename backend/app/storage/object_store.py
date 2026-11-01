"""本地对象存储。

三条硬规矩：
1. **原子写** —— 先写 `.part` 临时文件再 `os.replace`，避免半截文件被当成有效资产。
2. **只存相对路径** —— 数据库里永远是 `assets/xxx`，不是 `/Users/...`。
3. **配额前置** —— 系统盘只剩 11 GiB，写之前先算，宁可拒绝也不要把磁盘写满。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import mimetypes
import os
import secrets
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO

from app.config import settings
from app.errors import AppError
from app.logging import get_logger

log = get_logger(__name__)

THUMB_MAX_EDGE = 640
THUMB_QUALITY = 78

_IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_EXT_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "txt": "text/plain",
}


class StorageFull(AppError):
    code = "storage_full"
    http_status = 507


class AssetMissing(AppError):
    code = "asset_file_missing"
    http_status = 410


@dataclass(slots=True)
class StoredFile:
    rel_path: str
    bytes: int
    sha256: str
    width: int | None
    height: int | None
    thumb_rel_path: str | None
    ext: str
    mime: str


def root() -> Path:
    return settings.storage_root


def abs_path(rel_path: str) -> Path:
    """把相对路径解析成绝对路径，并挡住目录穿越。"""
    base = root().resolve()
    target = (base / rel_path).resolve()
    if not str(target).startswith(str(base)):
        raise AppError("非法存储路径", code="invalid_path", http_status=400)
    return target


def guess_mime(ext: str) -> str:
    return _EXT_MIME.get(ext.lower().lstrip("."), "application/octet-stream")


def ext_from_mime(mime: str, fallback: str = "bin") -> str:
    if mime in _IMAGE_EXT:
        return _IMAGE_EXT[mime]
    if mime in _EXT_MIME.values():
        for k, v in _EXT_MIME.items():
            if v == mime:
                return k
    guessed = mimetypes.guess_extension(mime or "")
    return guessed.lstrip(".") if guessed else fallback


def build_rel_path(project_id: str, asset_id: str, ext: str, *, thumb: bool = False) -> str:
    """assets/<project 前2位>/<project_id>/<asset_id>.<ext>（缩略图在 thumbs/ 下同构）"""
    shard = project_id[:2].upper()
    name = f"{asset_id}.{ext.lstrip('.')}"
    if thumb:
        return f"thumbs/{shard}/{project_id}/{name}"
    return f"assets/{shard}/{project_id}/{name}"


# ---------------- 配额 ----------------


def usage_bytes() -> int:
    """统计存储根目录占用。资产量大时改用数据库求和更快，v1 先以库为准。"""
    total = 0
    base = root()
    if not base.exists():
        return 0
    for dirpath, _dirnames, filenames in os.walk(base):
        for fn in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                continue
    return total


def quota_state() -> dict[str, int | float]:
    quota = settings.storage_quota_bytes
    used = usage_bytes()
    return {
        "quota_bytes": quota,
        "used_bytes": used,
        "free_bytes": max(0, quota - used),
        "used_ratio": round(used / quota, 4) if quota else 0.0,
    }


def ensure_capacity(incoming: int) -> None:
    quota = settings.storage_quota_bytes
    used = usage_bytes()
    if used + incoming > quota:
        raise StorageFull(
            f"存储配额不足：已用 {used / 1024**3:.2f} GiB / 上限 {quota / 1024**3:.0f} GiB",
            detail={"used_bytes": used, "quota_bytes": quota, "incoming_bytes": incoming},
            hint="清理旧资产或在 .env 调大 STORAGE_QUOTA_GB",
        )


# ---------------- 图片探测与缩略图 ----------------


def _probe_image(data: bytes) -> tuple[int | None, int | None]:
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(data)) as im:
            return im.width, im.height
    except Exception:  # noqa: BLE001 - 探测失败不该让上传失败
        return None, None


def _make_thumb(data: bytes) -> bytes | None:
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(data)) as im:
            im = im.convert("RGB")
            im.thumbnail((THUMB_MAX_EDGE, THUMB_MAX_EDGE))
            buf = BytesIO()
            im.save(buf, format="WEBP", quality=THUMB_QUALITY, method=4)
            return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None


# ---------------- 写 / 读 ----------------


def _atomic_write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + f".part{secrets.token_hex(4)}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def put_bytes(
    project_id: str,
    asset_id: str,
    data: bytes,
    *,
    mime: str = "",
    make_thumb: bool = True,
    check_quota: bool = True,
) -> StoredFile:
    """同步落盘。调用方用 asyncio.to_thread 包一层，别阻塞事件循环。"""
    if check_quota:
        ensure_capacity(len(data))

    ext = ext_from_mime(mime)
    rel = build_rel_path(project_id, asset_id, ext)
    target = abs_path(rel)
    _atomic_write(target, data)

    width = height = None
    thumb_rel: str | None = None

    if mime.startswith("image/"):
        width, height = _probe_image(data)
        if make_thumb:
            thumb = _make_thumb(data)
            if thumb:
                thumb_rel = build_rel_path(project_id, asset_id, "webp", thumb=True)
                _atomic_write(abs_path(thumb_rel), thumb)

    return StoredFile(
        rel_path=rel,
        bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        width=width,
        height=height,
        thumb_rel_path=thumb_rel,
        ext=ext,
        mime=mime or guess_mime(ext),
    )


def put_stream(
    project_id: str,
    asset_id: str,
    src: BinaryIO,
    *,
    mime: str = "",
    limit_bytes: int | None = None,
) -> StoredFile:
    """大文件（视频）边读边写，避免整份读进内存。"""
    ext = ext_from_mime(mime)
    rel = build_rel_path(project_id, asset_id, ext)
    target = abs_path(rel)
    target.parent.mkdir(parents=True, exist_ok=True)

    tmp = target.with_suffix(target.suffix + f".part{secrets.token_hex(4)}")
    hasher = hashlib.sha256()
    total = 0
    width = height = None
    thumb_rel: str | None = None
    try:
        with open(tmp, "wb") as fh:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if limit_bytes is not None and total > limit_bytes:
                    raise AppError(
                        f"文件超过上限 {limit_bytes // 1024 // 1024} MiB",
                        code="file_too_large",
                        http_status=413,
                    )
                hasher.update(chunk)
                fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        ensure_capacity(total)
        os.replace(tmp, target)
        # 图片走流式上传时也要出缩略图（尾帧截帧就是图片，不能只有原图没缩略图）
        if mime.startswith("image/"):
            data = target.read_bytes()
            width, height = _probe_image(data)
            thumb = _make_thumb(data)
            if thumb:
                thumb_rel = build_rel_path(project_id, asset_id, "webp", thumb=True)
                _atomic_write(abs_path(thumb_rel), thumb)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    return StoredFile(
        rel_path=rel,
        bytes=total,
        sha256=hasher.hexdigest(),
        width=width,
        height=height,
        thumb_rel_path=thumb_rel,
        ext=ext,
        mime=mime or guess_mime(ext),
    )


def read_bytes(rel_path: str) -> bytes:
    path = abs_path(rel_path)
    if not path.exists():
        raise AssetMissing("资产文件不在磁盘上")
    return path.read_bytes()


def exists(rel_path: str) -> bool:
    try:
        return abs_path(rel_path).exists()
    except AppError:
        return False


def delete(rel_path: str | None) -> None:
    if not rel_path:
        return
    try:
        abs_path(rel_path).unlink(missing_ok=True)
    except AppError:
        return


def disk_free_bytes() -> int:
    try:
        return shutil.disk_usage(root()).free
    except OSError:
        return 0


# ---------------- 签名 URL ----------------

SIGN_TTL = timedelta(hours=6)


def _sign(rel_path: str, exp: int) -> str:
    msg = f"{rel_path}|{exp}".encode()
    digest = hmac.new(settings.jwt_secret.encode(), msg, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def sign_path(rel_path: str, *, ttl: timedelta = SIGN_TTL) -> tuple[int, str]:
    exp = int((datetime.now(timezone.utc) + ttl).timestamp())
    return exp, _sign(rel_path, exp)


def verify_sign(rel_path: str, exp: int, sig: str) -> None:
    if exp < int(time.time()):
        raise AppError("链接已过期", code="signature_expired", http_status=403)
    if not hmac.compare_digest(_sign(rel_path, exp), sig):
        raise AppError("签名无效", code="signature_invalid", http_status=403)


# ---------------- 异步包装 ----------------


async def aput_bytes(project_id: str, asset_id: str, data: bytes, **kwargs) -> StoredFile:
    return await asyncio.to_thread(put_bytes, project_id, asset_id, data, **kwargs)


async def aput_stream(project_id: str, asset_id: str, src: BinaryIO, **kwargs) -> StoredFile:
    return await asyncio.to_thread(put_stream, project_id, asset_id, src, **kwargs)


async def aread_bytes(rel_path: str) -> bytes:
    return await asyncio.to_thread(read_bytes, rel_path)


async def adelete(rel_path: str | None) -> None:
    await asyncio.to_thread(delete, rel_path)


async def aquota_state() -> dict[str, int | float]:
    return await asyncio.to_thread(quota_state)
