"""ORM → dict 序列化。手写比 pydantic 模型更好控字段与嵌套。"""

from __future__ import annotations

from typing import Any

from app.domain.models.script import ScriptBeat, ScriptEpisode, ScriptScene
from app.domain.models.storyboard import StoryboardSegment, StoryboardShot


def beat_out(b: ScriptBeat) -> dict[str, Any]:
    return {
        "id": b.id,
        "beat_no": b.beat_no,
        "kind": b.kind,
        "characters": b.characters_json or [],
        "dialogue": b.dialogue,
        "action": b.action,
        "stage_note": b.stage_note,
        "tone": b.tone,
        "est_seconds": b.est_seconds,
    }


def scene_out(s: ScriptScene, *, with_beats: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": s.id,
        "scene_no": s.scene_no,
        "location": s.location,
        "time_of_day": s.time_of_day,
        "int_ext": s.int_ext,
        "source_start_s": s.source_start_s,
        "source_end_s": s.source_end_s,
        "asset_location": s.asset_location,
        "asset_zone": s.asset_zone,
        "asset_description": s.asset_description,
        "dramatic_goal": s.dramatic_goal,
        "power_geometry": s.power_geometry,
        "asset_prompt": s.asset_prompt,
        "characters": s.characters_json or [],
        "status": s.status,
    }
    if with_beats:
        data["beats"] = [beat_out(b) for b in s.beats]
    return data


def episode_out(e: ScriptEpisode, *, with_scenes: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": e.id,
        "project_id": e.project_id,
        "episode_no": e.episode_no,
        "title": e.title,
        "logline": e.logline,
        "target_duration_s": e.target_duration_s,
        "status": e.status,
        "cast": e.cast_json or [],
        "props": e.props_json or [],
        "created_at": e.created_at.isoformat(),
        "updated_at": e.updated_at.isoformat(),
    }
    if with_scenes:
        data["scenes"] = [scene_out(s) for s in e.scenes]
        data["beat_total"] = sum(len(s.beats) for s in e.scenes)
        data["est_seconds"] = sum(b.est_seconds or 0 for s in e.scenes for b in s.beats)
        from app.domain.services.script_writer_service import quality_report_from_metrics

        data["quality"] = quality_report_from_metrics(
            est_seconds=int(data["est_seconds"] or 0),
            target_duration_s=int(e.target_duration_s or 0),
            scene_count=len(e.scenes),
            beat_count=int(data["beat_total"] or 0),
            dialogue_chars=sum(
                len(b.dialogue or "")
                for s in e.scenes
                for b in s.beats
                if b.kind == "dialogue"
            ),
        )
    return data


def shot_out(s: StoryboardShot) -> dict[str, Any]:
    return {
        "id": s.id,
        "shot_no": s.shot_no,
        "beat_start": s.beat_start,
        "beat_end": s.beat_end,
        "duration_s": float(s.duration_s or 0),
        "shot_size": s.shot_size,
        "camera_view": s.camera_view,
        "camera_move": s.camera_move,
        "anchor_character": s.anchor_character,
        "narrative_function": s.narrative_function,
        "expression": s.expression,
        "emphasis": s.emphasis,
        "state_before": s.state_before,
        "state_after": s.state_after,
        "action": s.action,
        "sound": s.sound,
        "dialogue": s.dialogue,
        "tone": s.tone,
        "light": s.light,
        "keyframe_asset_id": s.keyframe_asset_id,
    }


def segment_out(g: StoryboardSegment, *, with_shots: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": g.id,
        "scene_id": g.scene_id,
        "project_id": g.project_id,
        "segment_no": g.segment_no,
        "beat_start": g.beat_start,
        "beat_end": g.beat_end,
        "target_duration_s": g.target_duration_s,
        "splice_mode": g.splice_mode,
        "model": g.model,
        "resolution": g.resolution,
        "ratio": g.ratio,
        "qc_status": g.qc_status,
        "node_ref": g.node_ref,
        "render_asset_id": g.render_asset_id,
        "seven_seg_json": g.seven_seg_json or {},
        "created_at": g.created_at.isoformat(),
        "updated_at": g.updated_at.isoformat(),
    }
    if with_shots:
        data["shots"] = [shot_out(s) for s in g.shots]
        data["shot_count"] = len(g.shots)
        data["shot_seconds"] = round(sum(float(s.duration_s or 0) for s in g.shots), 2)
    return data
