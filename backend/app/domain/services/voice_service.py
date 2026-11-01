"""Character voice cloning and per-segment dialogue reference generation."""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
import wave
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.asset import Asset
from app.domain.models.user import AppUser
from app.domain.services import activity_log, asset_service, project_service, provider_service
from app.errors import ProviderError, ValidationError
from app.providers.base import ProviderError_
from app.providers.compshare_speech import CompShareSpeech
from app.storage import object_store
from app.utils.ids import new_id


def wav_duration_ms(data: bytes) -> int:
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            frames = audio.getnframes()
            rate = audio.getframerate()
            if rate <= 0:
                raise ValueError("invalid sample rate")
            return round(frames * 1000 / rate)
    except (wave.Error, EOFError, ValueError) as exc:
        raise ValidationError(
            "音色样本不是有效的 PCM WAV",
            code="voice_wav_invalid",
            hint="请重新从试音视频提取，或上传可正常播放的音频",
        ) from exc


def _provider_error(exc: ProviderError_) -> ProviderError:
    hint = exc.hint or "请检查 CompShare H3 Key、积分余额和参考音频后重试"
    return ProviderError(
        exc.message,
        provider="compshare",
        upstream_status=exc.status,
        upstream_body=exc.body,
        code=exc.code,
        hint=hint,
    )


async def _speech_client(session: AsyncSession) -> CompShareSpeech:
    key = await provider_service.get_api_key(session, "compshare")
    if not key:
        raise ValidationError(
            "尚未配置 CompShare H3 API Key",
            code="compshare_not_configured",
            hint="到供应商设置填写 H3 模块专属 sk-ml- Key",
        )
    base_url = await provider_service.get_base_url(session, "compshare")
    return CompShareSpeech(key, base_url)


async def clone_character_voice(
    session: AsyncSession,
    owner: AppUser,
    project_id: str,
    *,
    audio: bytes,
    name: str,
    character_name: str,
    anchor_code: str,
    target_id: str,
) -> Asset:
    await project_service.get_project(session, owner.id, project_id)
    duration_ms = wav_duration_ms(audio)
    if duration_ms < 500 or duration_ms > 15_000:
        raise ValidationError(
            f"音色样本时长 {duration_ms / 1000:.1f}s 不合格",
            code="voice_duration_invalid",
            hint="保留 0.5～15 秒的单人、无音乐、无混响对白",
        )
    activity_log.record(
        "voice",
        f"创建人物音色 · {character_name}",
        f"提取音轨 {duration_ms / 1000:.1f}s → 登记参考素材 → 创建 IndexTTS 2.5 永久音色",
        status="pending",
        project_id=project_id,
        meta={"character": character_name, "anchor": anchor_code, "phase": "voice_clone"},
    )
    client = await _speech_client(session)
    try:
        custom = await client.create_custom_voice(
            audio=audio,
            file_name="character-voice.wav",
            content_type="audio/wav",
            duration_ms=duration_ms,
            name=(name or f"{character_name} · 人物音色")[:64],
        )
    except ProviderError_ as exc:
        activity_log.record(
            "voice",
            f"人物音色创建失败 · {character_name}",
            exc.message,
            status="fail",
            project_id=project_id,
            meta={"character": character_name, "phase": "voice_clone_failed"},
        )
        raise _provider_error(exc) from exc

    asset = await asset_service.upload_asset(
        session,
        owner,
        project_id,
        filename="character-voice.wav",
        mime="audio/wav",
        stream=io.BytesIO(audio),
        role="voice",
        name=name or f"{character_name}音色 · 人物样片",
        anchor_code=anchor_code or None,
        target_kind="character_voice",
        target_id=target_id,
    )
    asset.duration_ms = duration_ms
    asset.meta_json = {
        **(asset.meta_json or {}),
        "voice_provider": "compshare",
        "voice_model": "IndexTTS-2.5",
        "custom_voice_id": custom.voice_id,
        "reference_asset_id": custom.asset_id,
        "character_name": character_name,
        "clone_status": "ready",
    }
    await session.commit()
    await session.refresh(asset)
    activity_log.record(
        "voice",
        f"人物音色已锁定 · {character_name}",
        f"IndexTTS 2.5 自定义音色已创建 · 样本 {duration_ms / 1000:.1f}s · 后续分段对白自动复用",
        status="ok",
        project_id=project_id,
        meta={
            "character": character_name,
            "asset_id": asset.id,
            "voice_id": custom.voice_id,
            "phase": "voice_clone_ready",
        },
    )
    return asset


def _pick_preset_voice(
    items: list[dict[str, Any]], *, target_id: str, gender: str
) -> dict[str, Any]:
    if not items:
        raise ValidationError(
            "当前语音服务没有可用的预设音色",
            code="preset_voice_unavailable",
        )
    known_gender = {
        "承泽": "male",
        "明川": "male",
        "猴哥": "male",
        "晚晴": "female",
        "知夏": "female",
    }
    known_matches = [
        item for item in items if known_gender.get(str(item.get("name") or "")) == gender
    ]
    gender_tokens = {
        "female": ("female", "woman", "girl", "女", "少女"),
        "male": ("male", "man", "boy", "男", "少年"),
    }
    tokens = gender_tokens.get(gender, ())
    matched = []
    for item in items:
        haystack = " ".join(
            [
                str(item.get("name") or ""),
                str(item.get("description") or ""),
                str(item.get("voice_type") or ""),
                " ".join(str(value) for value in item.get("style_tags") or []),
            ]
        ).lower()
        if tokens and any(token in haystack for token in tokens):
            matched.append(item)
    pool = known_matches or matched or items
    index = int(hashlib.sha256(target_id.encode()).hexdigest()[:8], 16) % len(pool)
    return pool[index]


async def generate_voice_audition(
    session: AsyncSession,
    owner: AppUser,
    project_id: str,
    *,
    character_name: str,
    anchor_code: str,
    target_id: str,
    text: str,
    gender: str,
    voice_style: str = "",
) -> Asset:
    """Generate a playable preset TTS audition before the user adopts it."""
    await project_service.get_project(session, owner.id, project_id)
    sample_text = text.strip()[:2000]
    if not sample_text:
        raise ValidationError("试音台词不能为空", code="voice_audition_text_empty")
    client = await _speech_client(session)
    try:
        preset = _pick_preset_voice(
            await client.list_voices("preset"), target_id=target_id, gender=gender
        )
        preset_id = str(preset.get("voice_id") or "")
        if not preset_id:
            raise ProviderError_("预设音色缺少 voice_id", body=preset)
        activity_log.record(
            "voice",
            f"生成试音音频 · {character_name}",
            f"IndexTTS 2.5 · {preset.get('name') or preset_id} · {len(sample_text)} 字",
            status="pending",
            project_id=project_id,
            meta={"character": character_name, "phase": "voice_audio_audition"},
        )
        result = await client.synthesize(
            voice_id=preset_id,
            voice_source="preset",
            text=sample_text,
            emotion_description=voice_style,
        )
    except ProviderError_ as exc:
        activity_log.record(
            "voice",
            f"试音音频生成失败 · {character_name}",
            exc.message,
            status="fail",
            project_id=project_id,
            meta={"character": character_name, "phase": "voice_audio_audition_failed"},
        )
        raise _provider_error(exc) from exc

    asset_id = new_id()
    stored = await object_store.aput_bytes(
        project_id,
        asset_id,
        result.audio,
        mime="audio/wav",
        make_thumb=False,
    )
    duration_ms = wav_duration_ms(result.audio)
    asset = Asset(
        id=asset_id,
        project_id=project_id,
        owner_id=owner.id,
        kind="audio",
        source="generated",
        role="voice_audition",
        name=f"{character_name} · 生成试音音频",
        mime=stored.mime,
        ext=stored.ext,
        bytes=stored.bytes,
        duration_ms=duration_ms,
        sha256=stored.sha256,
        rel_path=stored.rel_path,
        anchor_code=anchor_code or None,
        target_kind="voice_audio",
        target_id=target_id,
        remote_url=result.output_url[:1024],
        meta_json={
            "character_name": character_name,
            "preset_voice_id": preset_id,
            "preset_voice_name": str(preset.get("name") or ""),
            "speech_task_id": result.task_id,
            "speech_text": sample_text,
            "gender": gender,
            "voice_style": voice_style,
            "point_cost": result.point_cost,
        },
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    activity_log.record(
        "voice",
        f"试音音频已生成 · {character_name}",
        f"{duration_ms / 1000:.1f}s · 可试听后采用并固定",
        status="ok",
        project_id=project_id,
        meta={
            "character": character_name,
            "asset_id": asset.id,
            "phase": "voice_audio_audition_ready",
        },
    )
    return asset


@dataclass(slots=True)
class VoiceBinding:
    asset: Asset
    character_name: str
    character_anchor: str
    text: str
    emotion: str
    speed: float
    fingerprint: str


def _line_for_character(dialogue: str, character_name: str) -> str:
    value = dialogue.strip()
    if not value:
        return ""
    return re.sub(rf"^{re.escape(character_name)}\s*[：:]\s*", "", value).strip()


def _binding_for(
    asset: Asset,
    character_name: str,
    character_anchor: str,
    segment: Any,
) -> VoiceBinding | None:
    lines: list[str] = []
    emotions: list[str] = []
    for shot in sorted(segment.shots, key=lambda item: item.shot_no):
        dialogue = str(shot.dialogue or "").strip()
        anchor = str(shot.anchor_character or "").strip()
        matches = (
            anchor == character_anchor
            or anchor == character_name
            or character_name in anchor
            or dialogue.startswith(f"{character_name}：")
            or dialogue.startswith(f"{character_name}:")
        )
        if not dialogue or not matches:
            continue
        line = _line_for_character(dialogue, character_name)
        if line:
            lines.append(line)
        for value in (shot.tone, shot.expression, shot.emphasis):
            cleaned = str(value or "").strip()
            if cleaned and cleaned not in emotions:
                emotions.append(cleaned)
    if not lines:
        return None
    text = "\n".join(lines)
    billable_chars = len(re.findall(r"[\w\u4e00-\u9fff]", text))
    # Around four Chinese characters per second at speed 1.0. Fit the reference
    # inside the video segment without pushing natural dialogue past 2x speed.
    speed = max(0.75, min(2.0, billable_chars / max(1, int(segment.target_duration_s)) / 4.0))
    voice_id = str((asset.meta_json or {}).get("custom_voice_id") or "")
    emotion = "、".join(emotions)[:200]
    fingerprint = hashlib.sha256(
        f"{voice_id}\0{text}\0{speed:.2f}\0{emotion}\0{segment.id}".encode("utf-8")
    ).hexdigest()
    return VoiceBinding(
        asset=asset,
        character_name=character_name,
        character_anchor=character_anchor,
        text=text,
        emotion=emotion,
        speed=speed,
        fingerprint=fingerprint,
    )


async def _cached_dialogue_asset(
    session: AsyncSession, project_id: str, binding: VoiceBinding, segment_id: str
) -> Asset | None:
    rows = list(
        await session.scalars(
            select(Asset)
            .where(
                Asset.project_id == project_id,
                Asset.role == "dialogue",
                Asset.status == "ready",
                Asset.target_id == binding.asset.target_id,
            )
            .order_by(Asset.created_at.desc())
            .limit(30)
        )
    )
    for row in rows:
        meta = row.meta_json or {}
        if meta.get("segment_id") == segment_id and meta.get("speech_fingerprint") == binding.fingerprint:
            return row
    return None


async def prepare_segment_dialogue_audio(
    session: AsyncSession,
    owner: AppUser,
    segment: Any,
    voices: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if len(voices) > 3:
        raise ValidationError("H3 单段最多配置 3 个说话人音色")
    await project_service.get_project(session, owner.id, segment.project_id)
    bindings: list[VoiceBinding] = []
    output: list[dict[str, Any]] = []
    for item in voices:
        asset_id = str(item.get("asset_id") or "")
        character_name = str(item.get("character_name") or "").strip()
        character_anchor = str(item.get("character_anchor") or "").strip()
        asset = await asset_service.get_owned_asset(session, owner, asset_id)
        if asset.project_id != segment.project_id or asset.kind != "audio":
            raise ValidationError("人物音色资产与当前项目不匹配")
        binding = _binding_for(asset, character_name, character_anchor, segment)
        if binding is None:
            continue
        voice_id = str((asset.meta_json or {}).get("custom_voice_id") or "")
        if not voice_id:
            output.append(
                {
                    "asset_id": asset.id,
                    "character_name": character_name,
                    "mode": "reference",
                    "cached": True,
                }
            )
            continue
        cached = await _cached_dialogue_asset(session, segment.project_id, binding, segment.id)
        if cached is not None:
            output.append(
                {
                    "asset_id": cached.id,
                    "character_name": character_name,
                    "mode": "synthesized",
                    "cached": True,
                }
            )
            continue
        bindings.append(binding)

    if not bindings:
        return output

    activity_log.record(
        "voice",
        f"合成分段对白 · 段{segment.segment_no}",
        "、".join(f"{item.character_name} {len(item.text)}字" for item in bindings)
        + " · 使用已锁定 IndexTTS 2.5 人物音色",
        status="pending",
        project_id=segment.project_id,
        meta={"segment_id": segment.id, "phase": "dialogue_synthesis"},
    )
    client = await _speech_client(session)

    async def synthesize(binding: VoiceBinding):
        voice_id = str((binding.asset.meta_json or {}).get("custom_voice_id") or "")
        return binding, await client.synthesize(
            voice_id=voice_id,
            text=binding.text,
            speed=binding.speed,
            emotion_description=binding.emotion,
        )

    try:
        results = await asyncio.gather(*(synthesize(binding) for binding in bindings))
    except ProviderError_ as exc:
        activity_log.record(
            "voice",
            f"分段对白合成失败 · 段{segment.segment_no}",
            exc.message,
            status="fail",
            project_id=segment.project_id,
            meta={"segment_id": segment.id, "phase": "dialogue_synthesis_failed"},
        )
        raise _provider_error(exc) from exc

    for binding, result in results:
        asset_id = new_id()
        stored = await object_store.aput_bytes(
            segment.project_id,
            asset_id,
            result.audio,
            mime="audio/wav",
            make_thumb=False,
        )
        duration_ms = wav_duration_ms(result.audio)
        asset = Asset(
            id=asset_id,
            project_id=segment.project_id,
            owner_id=owner.id,
            kind="audio",
            source="generated",
            role="dialogue",
            name=f"段{segment.segment_no} · {binding.character_name}对白",
            mime=stored.mime,
            ext=stored.ext,
            bytes=stored.bytes,
            duration_ms=duration_ms,
            sha256=stored.sha256,
            rel_path=stored.rel_path,
            thumb_rel_path=None,
            anchor_code=binding.character_anchor or binding.asset.anchor_code,
            target_kind="segment_voice",
            target_id=binding.asset.target_id,
            remote_url=result.output_url[:1024],
            meta_json={
                "segment_id": segment.id,
                "character_name": binding.character_name,
                "source_voice_asset_id": binding.asset.id,
                "custom_voice_id": (binding.asset.meta_json or {}).get("custom_voice_id"),
                "speech_task_id": result.task_id,
                "speech_text": binding.text,
                "speech_fingerprint": binding.fingerprint,
                "speed": binding.speed,
                "emotion_description": binding.emotion,
                "point_cost": result.point_cost,
            },
        )
        session.add(asset)
        await session.flush()
        output.append(
            {
                "asset_id": asset.id,
                "character_name": binding.character_name,
                "mode": "synthesized",
                "cached": False,
                "duration_ms": duration_ms,
            }
        )
    await session.commit()
    activity_log.record(
        "voice",
        f"分段对白已合成 · 段{segment.segment_no}",
        f"{len(results)} 个人物音轨已生成并自动绑定为 H3 参考音频",
        status="ok",
        project_id=segment.project_id,
        meta={
            "segment_id": segment.id,
            "asset_ids": [item["asset_id"] for item in output],
            "phase": "dialogue_synthesis_ready",
        },
    )
    return output


__all__ = [
    "clone_character_voice",
    "prepare_segment_dialogue_audio",
    "wav_duration_ms",
]
