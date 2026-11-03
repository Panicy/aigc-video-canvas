"""剧本与分镜路由。"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Body, File, UploadFile

from app.deps import CurrentUser, SessionDep
from app.domain import camera_rules, script_parser
from app.domain.script_file import MAX_SCRIPT_FILE_BYTES, extract_script_text
from app.domain.schemas.serialize import episode_out, segment_out
from app.domain.services import project_service, script_service, storyboard_service, subject_prompt_service
from app.domain.services.script_writer_service import quality_report_from_metrics
from app.errors import ValidationError
router = APIRouter(tags=["director"])


# ---------------- 集 ----------------


@router.get("/projects/{project_id}/episodes")
async def list_episodes(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    rows = await script_service.list_episodes(session, project_id)
    return {"total": len(rows), "items": [episode_out(e, with_scenes=False) for e in rows]}


@router.post("/projects/{project_id}/episodes", status_code=201)
async def create_episode(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    episode = await script_service.create_episode(
        session,
        user.id,
        project_id,
        episode_no=int(payload.get("episode_no") or 0),
        title=str(payload.get("title") or ""),
        logline=str(payload.get("logline") or ""),
        target_duration_s=int(payload.get("target_duration_s") or 0),
    )
    return episode_out(episode, with_scenes=False)


@router.get("/episodes/{episode_id}")
async def get_episode(
    episode_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    episode = await script_service.get_episode_detail(session, "", episode_id)
    return episode_out(episode)


@router.put("/episodes/{episode_id}")
async def upsert_episode(
    episode_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """整集覆盖写入（含场与节拍）。project_id 从 body 取。"""
    project_id = str(payload.get("project_id") or "")
    episode = await script_service.upsert_episode(session, user.id, project_id, payload)
    data = episode_out(episode)
    quality = quality_report_from_metrics(
        est_seconds=int(data.get("est_seconds") or 0),
        target_duration_s=int(episode.target_duration_s or 0),
        scene_count=len(data.get("scenes") or []),
        beat_count=int(data.get("beat_total") or 0),
        dialogue_chars=sum(
            len(str(b.get("dialogue") or ""))
            for sc in (data.get("scenes") or [])
            for b in (sc.get("beats") or [])
            if b.get("kind") == "dialogue"
        ),
    )
    if episode.status not in {"outline", "locked"}:
        episode.status = "draft" if quality["ok"] else "needs_revision"
        await session.commit()
        data["status"] = episode.status
    data["quality"] = quality
    return data


@router.delete("/episodes/{episode_id}", status_code=204)
async def delete_episode(
    episode_id: str,
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> None:
    await script_service.delete_episode(session, project_id, episode_id)


@router.get("/episodes/{episode_id}/beat-coverage")
async def beat_coverage(
    episode_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    return await storyboard_service.beat_coverage(session, episode_id)


# ---------------- 段 ----------------


@router.get("/scenes/{scene_id}/segments")
async def list_segments(
    scene_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    rows = await storyboard_service.list_segments(session, scene_id)
    return {"total": len(rows), "items": [segment_out(g) for g in rows]}


@router.get("/episodes/{episode_id}/segments")
async def list_segments_by_episode(
    episode_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    rows = await storyboard_service.list_segments_by_episode(session, episode_id)
    return {"total": len(rows), "items": [segment_out(g) for g in rows]}


@router.put("/segments")
async def upsert_segment(
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """整段批量写入（段头 + 全部镜头）。body 需带 project_id 与 scene_id。"""
    project_id = str(payload.get("project_id") or "")
    seg = await storyboard_service.upsert_segment(session, user.id, project_id, payload)
    return segment_out(seg)


@router.get("/segments/{segment_id}")
async def get_segment(
    segment_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    seg = await storyboard_service.get_segment(session, segment_id)
    return segment_out(seg)


@router.delete("/segments/{segment_id}", status_code=204)
async def delete_segment(
    segment_id: str, user: CurrentUser, session: SessionDep
) -> None:
    await storyboard_service.delete_segment(session, segment_id)


@router.post("/segments/{segment_id}/compile")
async def compile_segment(
    segment_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """编译七段式投喂稿 + 顺带跑机位质检与字数门禁。"""
    return await storyboard_service.compile_segment(session, user.id, segment_id)


@router.post("/segments/{segment_id}/h3-prompt")
async def compile_h3_prompt(
    segment_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """按实际参考素材编译 H3 原生三字段/六段式，并执行 H1~H15 门禁。"""
    from app.domain.services import h3_prompt_service

    return await h3_prompt_service.compile_h3_prompt(
        session,
        user.id,
        segment_id,
        first_frame_asset_id=payload.get("first_frame_asset_id"),
        last_frame_asset_id=payload.get("last_frame_asset_id"),
        reference_asset_ids=payload.get("reference_asset_ids") or [],
        reference_video_asset_ids=payload.get("reference_video_asset_ids") or [],
        reference_audio_asset_ids=payload.get("reference_audio_asset_ids") or [],
        model=payload.get("model"),
    )


@router.post("/segments/{segment_id}/dialogue-audios")
async def prepare_segment_dialogue_audios(
    segment_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """Synthesize this segment's exact lines with each character's cloned voice."""
    from app.domain.services import storyboard_service, voice_service

    segment = await storyboard_service.get_segment(session, segment_id)
    voices = payload.get("voices") or []
    if not isinstance(voices, list):
        raise ValidationError("voices 必须是数组")
    items = await voice_service.prepare_segment_dialogue_audio(
        session, user, segment, [item for item in voices if isinstance(item, dict)]
    )
    return {"items": items, "total": len(items)}


@router.post("/segments/{segment_id}/qc")
async def qc_segment(
    segment_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    return await storyboard_service.qc_segment(session, segment_id)


@router.post("/segments/{segment_id}/repair-storyboard-contract")
async def repair_storyboard_contract(
    segment_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """按正式镜头重建故事板动作相位，不改镜头、时长和已有视频。"""
    segment = await storyboard_service.repair_segment_storyboard_contract(
        session, user.id, segment_id
    )
    return {
        "segment": segment_out(segment),
        "message": "故事板结构已按正式镜头修复；旧故事板图已过期，请重新生成图片",
    }


@router.post("/segments/{segment_id}/stage-layout/auto")
async def auto_stage_layout(
    segment_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """把已有智能体分镜编译成可视化场景布置，不额外调用大模型。"""
    layout = await storyboard_service.auto_stage_layout(
        session, user.id, segment_id
    )
    return {"stage_layout": layout, "message": "已按剧本调度与正式镜头自动布置导演台"}


@router.put("/segments/{segment_id}/stage-layout")
async def update_stage_layout(
    segment_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """保存导演台人物、摄影机与空间锚点，并使 H3 编译缓存失效。"""
    layout = await storyboard_service.update_stage_layout(
        session, user.id, segment_id, payload.get("stage_layout")
    )
    return {"stage_layout": layout, "message": "导演台已保存并同步到 H3 空间约束"}


@router.get("/camera-enums")
async def camera_enums() -> dict[str, Any]:
    """机位三要素的合法枚举与规则摘要。"""
    return camera_rules.enum_payload()


# ---------------- 场次成片（自动拆镜 + 七段式方案） ----------------


@router.post("/scenes/{scene_id}/auto-storyboard")
async def auto_storyboard(
    scene_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """按漫剧老李技能设计文字分镜、H3 生成段和故事板；已有段不覆盖。"""
    return await storyboard_service.auto_storyboard_scene(
        session,
        user.id,
        scene_id,
        force=bool(payload.get("force")),
        model=str(payload.get("model") or "").strip() or None,
    )


@router.post("/scenes/{scene_id}/video-plan")
async def scene_video_plan(
    scene_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """场次成片方案：人物 / 场景 / 道具 / 机位 → 七段式投喂稿 + 关联设定图。"""
    return await storyboard_service.scene_video_plan(session, user.id, scene_id)


@router.get("/scenes/{scene_id}/seam-report")
async def scene_seam_report(
    scene_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """段缝衔接报告（尾帧锚定法）。

    返回相邻段的接缝关系：末镜终点景别 → 首镜起点景别、落差级数、
    接缝式别、尾帧（SEAM）登记状态、段缝质检问题（S1~S4）。
    """
    return await storyboard_service.scene_seam_report(session, user.id, scene_id)


@router.post("/scenes/{scene_id}/segments/{segment_id}/seam-frame", status_code=201)
async def register_seam_frame(
    scene_id: str,
    segment_id: str,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """登记一段的尾帧截帧（图SEAM-{段号}）。

    尾帧锚定法第 2 步：截取上一段视频的真实末帧，作为下一段的画面依据。
    服务端不解视频 —— 抽帧在浏览器端做（`<video>` + canvas），这里只落库登记。
    """
    seg = await storyboard_service.get_segment(session, segment_id)
    if seg.scene_id != scene_id:
        raise ValidationError("该段不属于这一场")
    return await storyboard_service.register_seam_frame(
        session,
        user,
        seg.project_id,
        segment_id,
        filename=file.filename or "seam.png",
        mime=file.content_type or "image/png",
        stream=file.file,
    )


@router.get("/projects/{project_id}/subject-anchors")
async def subject_anchors(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """全剧设定锚点表：人物 / 场景 / 道具 的统一锚点码（@CHR-001 / @SCN-001 / @PRP-001）。

    设定图的 anchor_code 与七段式里的锚点必须同码，否则模型对不上号。
    """
    await project_service.get_project(session, user.id, project_id)
    return await script_service.subject_anchors(session, project_id)


@router.get("/projects/{project_id}/scene-spatial-contracts")
async def scene_spatial_contracts(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """全剧场景空间合同：从正文动作自动归纳资产图必须具备的结构。"""
    await project_service.get_project(session, user.id, project_id)
    items = await subject_prompt_service.scene_spatial_contracts(session, project_id)
    return {"total": len(items), "items": items}


# ---------------- 剧本文本解析（规则版，不调 LLM） ----------------


@router.post("/projects/{project_id}/script-parse")
async def parse_script(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """把剧本文本解析成结构化草稿：全剧梗概 + 逐集（人物 / 道具候选 / 场次节拍）。

    只解析不落库 —— 前端拿去做预览，用户勾选确认后才走 from-parse。
    文本按「第N集」切分；没有集标题时退化为单集（顶层字段即第一集）。
    """
    text = str(payload.get("text") or "")
    if len(text.strip()) < 10:
        raise ValidationError("文本太短，至少贴 10 个字")
    if len(text) > 200_000:
        raise ValidationError("文本超过 20 万字，请分批")
    # 归属校验：顺带确认项目存在且是自己的
    await project_service.get_project(session, user.id, project_id)
    return script_parser.full_to_dict(script_parser.parse_script_full(text))


@router.post("/projects/{project_id}/script-file-parse")
async def parse_script_file(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Extract and parse an uploaded TXT/Markdown/Fountain/DOCX screenplay.

    The source file is held in memory only. This endpoint never writes episodes; the user still
    reviews the same structured preview used by pasted text before importing anything.
    """
    await project_service.get_project(session, user.id, project_id)
    raw = await file.read(MAX_SCRIPT_FILE_BYTES + 1)
    text = extract_script_text(file.filename or "", raw)
    parsed = script_parser.full_to_dict(script_parser.parse_script_full(text))
    return {
        **parsed,
        "source_file": {
            "name": file.filename or "未命名剧本",
            "chars": len(text),
            "bytes": len(raw),
        },
    }


@router.post("/script-file-parse")
async def parse_script_file_before_project(
    user: CurrentUser,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Validate and preview a screenplay before its project is created."""
    del user  # 只需认证；解析过程不读取或写入用户项目
    raw = await file.read(MAX_SCRIPT_FILE_BYTES + 1)
    text = extract_script_text(file.filename or "", raw)
    parsed = script_parser.full_to_dict(script_parser.parse_script_full(text))
    return {
        **parsed,
        "source_file": {
            "name": file.filename or "未命名剧本",
            "chars": len(text),
            "bytes": len(raw),
        },
    }


@router.post("/projects/{project_id}/episodes/from-parse", status_code=201)
async def create_episode_from_parse(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """把「解析预览里确认过的草稿」落成一集。

    body: { episode_no, parsed: ParseResult 结构, target_duration_s?, logline? }
    parsed 里 props 带 confirmed:true 或 confidence=high 的才会落道具。
    """
    parsed = payload.get("parsed")
    if not isinstance(parsed, dict):
        raise ValidationError("缺少 parsed（解析预览确认后的结构）")
    episode_no = int(payload.get("episode_no") or 0)
    if episode_no <= 0:
        raise ValidationError("episode_no 必须从 1 开始")

    episode = await _episode_from_parse(session, user.id, project_id, episode_no, parsed, payload)
    data = episode_out(episode)
    return {
        **{k: data[k] for k in ("id", "episode_no", "title", "status")},
        "scenes": len(data["scenes"]),
        "beats": data["beat_total"],
        "est_seconds": data["est_seconds"],
        "cast": len(episode_payload_cast(parsed)),
        "props": len(episode_payload_props(parsed)),
    }


@router.post("/projects/{project_id}/episodes/from-parse-batch", status_code=201)
async def create_episodes_from_parse_batch(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """批量落库：一次建多集（「先建前 3 集试读」/「续写剩余集」都走这里）。

    body: { episodes: [{episode_no, parsed, logline?}], target_duration_s? }
    逐集 upsert；某集失败不阻塞其余集，错误在该集结果里返回。
    """
    items = payload.get("episodes")
    if not isinstance(items, list) or not items:
        raise ValidationError("缺少 episodes 数组")
    target_s = int(payload.get("target_duration_s") or 0)

    results: list[dict[str, Any]] = []
    ok = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        parsed = it.get("parsed")
        if not isinstance(parsed, dict):
            continue
        episode_no = int(it.get("episode_no") or 0)
        if episode_no <= 0:
            continue
        try:
            episode = await _episode_from_parse(
                session,
                user.id,
                project_id,
                episode_no,
                parsed,
                {"target_duration_s": target_s, "logline": it.get("logline") or ""},
            )
            data = episode_out(episode)
            results.append(
                {
                    "ok": True,
                    "episode_no": episode_no,
                    "id": data["id"],
                    "title": data["title"],
                    "scenes": len(data["scenes"]),
                    "beats": data["beat_total"],
                }
            )
            ok += 1
        except Exception as exc:  # 单集失败不拖垮整批
            results.append(
                {"ok": False, "episode_no": episode_no, "error": str(exc)[:200]}
            )
    return {"created": ok, "total": len(results), "items": results}


async def _episode_from_parse(
    session: Any,
    user_id: str,
    project_id: str,
    episode_no: int,
    parsed: dict[str, Any],
    payload: dict[str, Any],
) -> Any:
    """from-parse 与 from-parse-batch 共用的落库逻辑。"""
    # 标题里的集号跟着实际集号走：「夜宴图·第三集」贴成第 5 集时不能还叫第三集
    title = str(parsed.get("title") or f"第 {episode_no} 集")
    title = re.sub(r"第\s*[一二三四五六七八九十百\d]+\s*集", f"第 {episode_no} 集", title, count=1)

    episode_payload = {
        "episode_no": episode_no,
        "title": title[:128],
        "logline": str(payload.get("logline") or "")[:2000],
        "target_duration_s": max(0, int(payload.get("target_duration_s") or 0)),
        "cast": [c for c in (parsed.get("cast") or []) if isinstance(c, dict)],
        "props": episode_payload_props(parsed),
        "scenes": [s for s in (parsed.get("scenes") or []) if isinstance(s, dict)],
    }
    return await script_service.upsert_episode(session, user_id, project_id, episode_payload)


def episode_payload_props(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        p
        for p in (parsed.get("props") or [])
        if isinstance(p, dict) and (p.get("confirmed") or p.get("confidence") == "high")
    ]


def episode_payload_cast(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in (parsed.get("cast") or []) if isinstance(c, dict)]
