"""MiniMax H3 原生提示词适配与门禁。

上游仍保存老李七段式中间稿；本服务在视频提交前按实际输入模式转换为
Ref2VA 六段式或 I2VA/FL2VA/L2VA 三字段，并执行 H1~H12 的关键门禁。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.domain import catalog
from app.domain.models.asset import Asset
from app.domain.models.script import ScriptScene
from app.domain.models.storyboard import StoryboardSegment
from app.errors import AppError, NotFound, ValidationError

REF_FIELDS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)
BASE_FIELDS = (
    "integrated_multimodal_description",
    "overall_soundscape",
    "non_diegetic_music",
)
LEGAL_RETENTION = (
    "fully_preserved",
    "partially_preserved",
    "attribute_transfer",
    "weak_reference",
    "fully_copy",
    "partially_copy",
    "reference",
)
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_TIMECODE_RE = re.compile(r"At\s+00:(\d{2})\.(\d{3})", re.I)
_NEGATIVE_RE = re.compile(
    r"(?:\b(?:do not|don't|without|avoid|forbid(?:den)?|no watermark|no subtitle)\b|不要|禁止|没有|不得)",
    re.I,
)

_COMPILE_LOCKS: dict[str, asyncio.Lock] = {}
H3_COMPILE_TIMEOUT_S = 90
H3_COMPILE_MAX_TOKENS = 1800


def _compile_extra_body(client: Any) -> dict[str, Any] | None:
    """H3 编译只需要结构化正文，Spark 不应消耗时间生成隐藏思考。"""
    model_name = str(getattr(client, "model", "") or "").lower()
    if model_name.startswith("spark-"):
        return {"thinking": {"type": "disabled"}}
    return None


def _panel_coverage(storyboard: dict[str, Any]) -> list[dict[str, Any]]:
    """覆盖表由结构化故事板确定，避免要求模型额外抄写并自证。"""
    return [
        {
            "panel_id": str(panel.get("panel_id") or f"panel-{index}"),
            "shot_no": int(panel.get("shot_no") or index),
        }
        for index, panel in enumerate(storyboard.get("panels") or [], 1)
        if isinstance(panel, dict)
    ]


def _normalize_dialogue_tags(text: str) -> str:
    """模型偶尔保留中文台词却漏写语言标签；这是格式修复，无需再次生成。"""
    def replace(match: re.Match[str]) -> str:
        content = match.group(1).strip()
        if _CJK_RE.search(content) and not content.startswith("[Chinese]"):
            content = f"[Chinese] {content}"
        return f"<d>{content}</d>"

    return re.sub(r"<d>(.*?)</d>", replace, text, flags=re.S | re.I)


def _json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("H3 转换结果没有 JSON 对象")
    # Spark 偶尔在 JSON 字符串内直接输出换行；strict=False 仅放宽控制字符解析，
    # 字段、时码、语言和内容仍由后续 H1~H12 门禁完整检查。
    value = json.loads(text[start : end + 1], strict=False)
    if not isinstance(value, dict):
        raise ValueError("H3 转换结果顶层必须是对象")
    return value


def mode_from_inputs(*, first_frame: str | None, last_frame: str | None, reference_ids: list[str]) -> str:
    if reference_ids:
        return "refs"
    if first_frame and last_frame:
        return "first_last"
    if first_frame:
        return "first"
    if last_frame:
        return "last"
    return "text"


def _strip_allowed_cjk(text: str) -> str:
    # 中文只允许出现在对白标签或双引号内的画内文字。
    text = re.sub(r"<d>.*?</d>", "", text, flags=re.S | re.I)
    text = re.sub(r'"[^"\n]*"', "", text)
    return text


def validate_fields(fields: dict[str, Any], *, mode: str, duration: int) -> list[dict[str, str]]:
    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    issues: list[dict[str, str]] = []
    for key in required:
        if not str(fields.get(key) or "").strip():
            issues.append({"rule": "H1", "severity": "fail", "message": f"缺少 H3 字段 {key}"})
    extras = [key for key in fields if key not in {*required, "instruction"}]
    if extras:
        issues.append({"rule": "H1", "severity": "fail", "message": f"出现非 H3 字段：{extras}"})

    body = "\n".join(str(fields.get(key) or "") for key in required)
    if _CJK_RE.search(_strip_allowed_cjk(body)):
        issues.append({"rule": "H4", "severity": "fail", "message": "H3 正文含未包入 <d> 或双引号的中文"})
    if "@CHR-" in body or "@SCN-" in body or "@PRP-" in body or "【" in body:
        issues.append({"rule": "H2", "severity": "fail", "message": "H3 正文残留七段式栏名或 @ 锚点"})
    if _NEGATIVE_RE.search(body):
        issues.append({"rule": "H8", "severity": "fail", "message": "H3 正文含否定式指导，应改写为正向可见内容"})

    detail_key = "detailed_description" if mode == "refs" else "integrated_multimodal_description"
    detail = str(fields.get(detail_key) or "")
    if "[Shot 1]" not in detail:
        issues.append({"rule": "H12", "severity": "fail", "message": "首镜缺少 [Shot 1] 具名主体锚定"})
    times = [int(sec) + int(ms) / 1000 for sec, ms in _TIMECODE_RE.findall(detail)]
    if any(value > duration for value in times) or times != sorted(times):
        issues.append({"rule": "H2", "severity": "fail", "message": "镜头时间码未递增或超过段时长"})

    if mode == "refs":
        retention = str(fields.get("retention_analysis") or "")
        if not any(token in retention for token in LEGAL_RETENTION):
            issues.append({"rule": "H6", "severity": "fail", "message": "retention_analysis 缺少合法保留度标记"})
        if re.search(r"\(S\d+\)", retention):
            issues.append({"rule": "H6", "severity": "fail", "message": "retention_analysis 不得包含说话人编号"})

    dialogue_tags = re.findall(r"<d>(.*?)</d>", body, flags=re.S | re.I)
    if any(_CJK_RE.search(item) and not item.strip().startswith("[Chinese]") for item in dialogue_tags):
        issues.append({"rule": "H4", "severity": "fail", "message": "中文对白必须以 <d>[Chinese] 开头"})
    if "台词" in body or "对白" in body:
        issues.append({"rule": "H4", "severity": "fail", "message": "H3 正文残留中文工作流词"})
    return issues


def format_prompt(fields: dict[str, Any], *, mode: str) -> str:
    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    blocks: list[str] = []
    instruction = str(fields.get("instruction") or "").strip()
    if instruction:
        blocks.extend([instruction, ""])
    for key in required:
        blocks.append(f"{key}:\n{str(fields.get(key) or '').strip()}")
    return "\n\n".join(blocks).strip()


def parse_formatted_prompt(text: str, *, mode: str) -> dict[str, str]:
    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    positions: list[tuple[int, str]] = []
    for key in required:
        match = re.search(rf"(?m)^{re.escape(key)}:\s*", text)
        if match:
            positions.append((match.start(), key))
    positions.sort()
    fields: dict[str, str] = {}
    for index, (start, key) in enumerate(positions):
        value_start = re.search(rf"(?m)^{re.escape(key)}:\s*", text[start:]).end() + start  # type: ignore[union-attr]
        value_end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        fields[key] = text[value_start:value_end].strip()
    return fields


def validate_h3_text(text: str, *, mode: str, duration: int) -> list[dict[str, str]]:
    return validate_fields(parse_formatted_prompt(text, mode=mode), mode=mode, duration=duration)


async def _asset_manifest(
    session: AsyncSession,
    project_id: str,
    *,
    mode: str,
    first_frame_asset_id: str | None,
    last_frame_asset_id: str | None,
    reference_asset_ids: list[str],
) -> list[dict[str, str]]:
    ids = [x for x in [first_frame_asset_id, last_frame_asset_id, *reference_asset_ids] if x]
    if not ids:
        return []
    rows = list(await session.scalars(select(Asset).where(Asset.id.in_(ids), Asset.project_id == project_id)))
    by_id = {row.id: row for row in rows}
    output: list[dict[str, str]] = []
    if mode != "refs":
        for number, asset_id in enumerate([x for x in [first_frame_asset_id, last_frame_asset_id] if x], 1):
            asset = by_id.get(str(asset_id))
            output.append({"label": f"<Picture {number}>", "name": asset.name if asset else "keyframe", "use": "first or last frame alignment"})
        return output
    for number, asset_id in enumerate(reference_asset_ids, 1):
        asset = by_id.get(asset_id)
        if asset is None:
            continue
        is_storyboard = asset.target_kind == "storyboard"
        output.append(
            {
                "label": f"<Picture {number}>" if is_storyboard else f"<Subject {number}>",
                "name": asset.name or asset.anchor_code or asset.role,
                "role": asset.role,
                "anchor": asset.anchor_code or "",
                "use": "weak_reference for action phases and composition" if is_storyboard else "identity, environment, or prop consistency",
            }
        )
    return output


def _instruction(mode: str, duration: int, shot_count: int) -> str:
    if mode == "first_last":
        return (
            "How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns "
            f"with the 0.00-second mark of the target video; Picture 2 (from Shot {shot_count}) aligns "
            f"with the {duration:.2f}-second mark of the target video."
        )
    if mode == "first":
        return "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced."
    if mode == "last":
        return (
            "How the reference pictures align with the target video — "
            f"<Picture 1> (from [Shot {shot_count}]) aligns with the {duration:.2f}-second mark of the target video."
        )
    return ""


async def _compile_h3_prompt(
    session: AsyncSession,
    owner_id: str,
    segment_id: str,
    *,
    first_frame_asset_id: str | None = None,
    last_frame_asset_id: str | None = None,
    reference_asset_ids: list[str] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    from app.domain.services import activity_log, agent_service, project_service

    segment = await session.scalar(
        select(StoryboardSegment)
        .where(StoryboardSegment.id == segment_id)
        .options(selectinload(StoryboardSegment.shots))
    )
    if segment is None:
        raise NotFound("分镜段不存在", detail={"segment_id": segment_id})
    project = await project_service.get_project(session, owner_id, segment.project_id)
    duration = int(segment.target_duration_s or 0)
    if duration not in catalog.VIDEO_DURATIONS:
        raise ValidationError(
            f"段{segment.segment_no} 时长 {duration}s 不是 H3 合法档位",
            code="h3_duration_invalid",
            hint="H3 生成段需为 4–15 秒整数；超出范围时请重新执行智能体拆镜",
        )
    refs = [value for value in (reference_asset_ids or []) if value]
    mode = mode_from_inputs(
        first_frame=first_frame_asset_id,
        last_frame=last_frame_asset_id,
        reference_ids=refs,
    )
    if mode == "text":
        # 无图 T2VA 同属三字段，但产品主流程要求用户明确选择素材；保留服务能力。
        mode = "text"
    scene = await session.get(ScriptScene, segment.scene_id)
    cached = dict(segment.seven_seg_json or {})
    storyboard = cached.get("storyboard") if isinstance(cached.get("storyboard"), dict) else {}
    shots = [
        {
            "shot_no": shot.shot_no,
            "duration_s": float(shot.duration_s or 0),
            "shot_size": shot.shot_size,
            "camera_view": shot.camera_view,
            "camera_move": shot.camera_move,
            "anchor_character": shot.anchor_character,
            "narrative_function": shot.narrative_function,
            "action": shot.action,
            "expression": shot.expression,
            "state_before": shot.state_before,
            "state_after": shot.state_after,
            "dialogue": shot.dialogue,
            "emphasis": shot.emphasis,
            "tone": shot.tone,
            "sound": shot.sound,
            "light": shot.light,
        }
        for shot in sorted(segment.shots, key=lambda item: item.shot_no)
    ]
    manifest = await _asset_manifest(
        session,
        segment.project_id,
        mode=mode,
        first_frame_asset_id=first_frame_asset_id,
        last_frame_asset_id=last_frame_asset_id,
        reference_asset_ids=refs,
    )
    fingerprint_source = json.dumps(
        {
            "mode": mode,
            "model": model or settings.llm_model,
            "duration": duration,
            "shots": shots,
            "storyboard": storyboard,
            "assets": manifest,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    fingerprint = hashlib.sha256(fingerprint_source.encode()).hexdigest()[:24]
    cache = cached.get("h3_prompt_cache") if isinstance(cached.get("h3_prompt_cache"), dict) else {}
    hit = cache.get(fingerprint) if isinstance(cache, dict) else None
    if isinstance(hit, dict) and hit.get("text"):
        return {**hit, "cached": True}

    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    source = {
        "mode": mode,
        "duration_seconds": duration,
        "ratio": segment.ratio,
        "style": (project.locks_json or {}).get("style_phrase") or (project.locks_json or {}).get("style_lock"),
        "scene": {
            "location": getattr(scene, "location", ""),
            "time_of_day": getattr(scene, "time_of_day", ""),
            "int_ext": getattr(scene, "int_ext", ""),
            "characters": getattr(scene, "characters_json", []) or [],
        },
        "shots": shots,
        "storyboard_panels": storyboard.get("panels") or [],
        "entrance_frame": storyboard.get("entrance_frame") or {},
        "exit_frame": storyboard.get("exit_frame") or {},
        "assets_in_request_order": manifest,
    }
    detail_word_min = max(140, round(duration / 15 * 350))
    detail_word_max = max(detail_word_min + 60, round(duration / 15 * 500))
    system = f"""You are the compact compiler for the installed Manju Lao Li V7.4.26 MiniMax H3 adapter.
Return one strict JSON object with these keys only, in this order: {json.dumps(required)}.

Hard rules:
- Write every field in English. Preserve Chinese dialogue verbatim only as <d>[Chinese] original text</d>.
- In the visual detail field, write [Shot 1] without a timecode. Start later shots with
  [Shot N] At 00:SS.mmm, followed by an official cut phrase such as "the camera cuts to".
- Keep every cut time increasing and within {duration} seconds. Cover every supplied shot and storyboard
  action phase without adding plot. Target {detail_word_min}-{detail_word_max} words for the visual detail.
- [Shot 1] starts with one named <Subject N> or <Picture N>. Keep all reference labels exactly as supplied.
- For Ref2VA, summary starts with "reference generation" and retention_analysis uses only
  fully_preserved, partially_preserved, attribute_transfer, or weak_reference.
- A storyboard sheet is weak_reference for action phases and composition, never a literal first frame.
- Put physical/environment sounds only in overall_soundscape and music only in non_diegetic_music.
- Use positive visible descriptions. Do not emit negative instructions, @ anchors, Chinese workflow labels,
  internal rules, markdown, explanations, or any key outside the required list."""
    user = "Compile this segment. Output strict JSON only:\n" + json.dumps(source, ensure_ascii=False, indent=2)
    client = await agent_service._client_for(session, model)
    activity_log.record(
        "storyboard",
        f"H3 原生稿编译 · 段{segment.segment_no}",
        f"{mode} · {duration}s · {len(manifest)} 个参考素材 · 单次生成后执行 H1~H12 门禁",
        status="pending",
        meta={"segment_id": segment.id, "mode": mode, "model": client.model, "phase": "h3_compile"},
        project_id=segment.project_id,
    )
    chunks: list[str] = []
    try:
        async with asyncio.timeout(H3_COMPILE_TIMEOUT_S):
            async for event in client.stream(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0.2,
                max_tokens=H3_COMPILE_MAX_TOKENS,
                label=f"H3原生提示词 · 段{segment.segment_no} · {mode}",
                extra_body=_compile_extra_body(client),
            ):
                if event.kind == "text":
                    chunks.append(event.text)
    except TimeoutError as exc:
        output_chars = sum(len(chunk) for chunk in chunks)
        activity_log.record(
            "storyboard",
            f"H3 原生稿编译超时 · 段{segment.segment_no}",
            (
                f"总等待超过 {H3_COMPILE_TIMEOUT_S}s，已停止本次编译 · "
                f"模型 {client.model} · 正文增量 {output_chars} 字"
            ),
            status="fail",
            meta={
                "segment_id": segment.id,
                "mode": mode,
                "model": client.model,
                "output_chars": output_chars,
                "phase": "h3_timeout",
            },
            project_id=segment.project_id,
        )
        raise AppError(
            f"H3 提示词编译超过 {H3_COMPILE_TIMEOUT_S} 秒，已自动停止",
            code="h3_compile_timeout",
            http_status=504,
            hint="可直接重试；若连续超时，请切换较快的大脑模型后再编译",
        ) from exc

    try:
        raw_fields = _json_object("".join(chunks))
        fields = {
            key: _normalize_dialogue_tags(str(raw_fields.get(key) or "").strip())
            for key in required
        }
        if _NEGATIVE_RE.search(fields.get("non_diegetic_music", "")):
            fields["non_diegetic_music"] = "Silence."
        detail_key = "detailed_description" if mode == "refs" else "integrated_multimodal_description"
        prompt_body = "\n".join(fields.values())
        missing_labels = [
            str(item.get("label") or "")
            for item in manifest
            if str(item.get("label") or "") and str(item.get("label") or "") not in prompt_body
        ]
        if missing_labels:
            fields[detail_key] += " Visual continuity follows " + ", ".join(missing_labels) + "."
        if mode == "refs":
            weak_labels = [
                str(item.get("label") or "")
                for item in manifest
                if item.get("use", "").startswith("weak_reference")
            ]
            if weak_labels and "weak_reference" not in fields["retention_analysis"]:
                fields["retention_analysis"] += " " + ", ".join(weak_labels) + ": weak_reference."
        instruction = _instruction(mode, duration, len(shots))
        if instruction:
            fields["instruction"] = instruction
        issues = validate_fields(fields, mode=mode, duration=duration)
        prompt_body = "\n".join(str(fields.get(key) or "") for key in required)
        missing_dialogues = [
            shot["dialogue"]
            for shot in shots
            if shot.get("dialogue") and str(shot["dialogue"]) not in prompt_body
        ]
        if missing_dialogues:
            issues.append(
                {
                    "rule": "H7",
                    "severity": "fail",
                    "message": f"原台词没有逐字进入 H3 <d>：{missing_dialogues[:3]}",
                }
            )
        failures = [item for item in issues if item["severity"] == "fail"]
        if failures:
            raise ValueError("；".join(item["message"] for item in failures))
    except (ValueError, json.JSONDecodeError) as exc:
        reason = str(exc)
        activity_log.record(
            "storyboard",
            f"H3 原生稿门禁失败 · 段{segment.segment_no}",
            reason,
            status="fail",
            meta={"segment_id": segment.id, "mode": mode, "model": client.model, "phase": "h3_gate"},
            project_id=segment.project_id,
        )
        raise ValidationError(
            "H3 原生提示词未通过门禁，已停止视频提交",
            code="h3_prompt_gate_failed",
            detail={"reason": reason, "segment_id": segment.id, "mode": mode},
            hint=f"门禁原因：{reason}",
        ) from exc

    text = format_prompt(fields, mode=mode)
    result = {
        "text": text,
        "fields": {key: fields[key] for key in required},
        "mode": mode,
        "duration": duration,
        "issues": issues,
        "panel_coverage": _panel_coverage(storyboard),
        "fingerprint": fingerprint,
        "cached": False,
    }
    cache[fingerprint] = result
    cached["h3_prompt_cache"] = cache
    segment.seven_seg_json = cached
    await session.commit()
    activity_log.record(
        "storyboard",
        f"H3 原生稿通过 · 段{segment.segment_no}",
        f"{len(text)} 字符 · {len(required)} 字段 · H1~H12 无阻断项",
        status="ok",
        meta={"segment_id": segment.id, "mode": mode, "chars": len(text), "phase": "h3_ready"},
        project_id=segment.project_id,
    )
    return result


async def compile_h3_prompt(
    session: AsyncSession,
    owner_id: str,
    segment_id: str,
    *,
    first_frame_asset_id: str | None = None,
    last_frame_asset_id: str | None = None,
    reference_asset_ids: list[str] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """同一生成段只允许一个 H3 编译任务；重复请求排队后直接命中缓存。"""
    lock = _COMPILE_LOCKS.setdefault(segment_id, asyncio.Lock())
    async with lock:
        return await _compile_h3_prompt(
            session,
            owner_id,
            segment_id,
            first_frame_asset_id=first_frame_asset_id,
            last_frame_asset_id=last_frame_asset_id,
            reference_asset_ids=reference_asset_ids,
            model=model,
        )


__all__ = [
    "compile_h3_prompt",
    "format_prompt",
    "mode_from_inputs",
    "parse_formatted_prompt",
    "validate_fields",
    "validate_h3_text",
]
