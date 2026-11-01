"""一整集的编排：剧本 → 分镜 → 画布。

这三步在任何驱动端（WorkBuddy 的 MCP、平台内置 Agent、批量脚本）都是固定连着做的，
拆开调用只会让调用方去记 scene_id、自己算 qc、再单独铺一次画布 —— 中间任何一步
失败，用户拿到的都是半成品。所以这里合成一个入口，两边共用同一份实现。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import camera_rules
from app.domain.models.user import AppUser
from app.domain.schemas.serialize import episode_out
from app.domain.services import canvas_service, script_service, storyboard_service
from app.errors import ValidationError


async def produce_episode(
    session: AsyncSession,
    user: AppUser,
    project_id: str,
    *,
    episode: dict[str, Any],
    segments: list[dict[str, Any]] | None = None,
    make_canvas: bool = True,
) -> dict[str, Any]:
    """一次落一整集：写剧本、切分镜（逐段质检）、铺成画布。

    segments 里可以只给 `scene_no`（场号），不必知道 scene_id —— 由这里解析。
    幂等：同一集/场/节拍/段号重复提交会覆盖，多余的删掉。
    """
    ep = await script_service.upsert_episode(session, user.id, project_id, episode)
    scene_ids = {sc.scene_no: sc.id for sc in ep.scenes}

    seg_reports: list[dict[str, Any]] = []
    for seg in segments or []:
        if not isinstance(seg, dict):
            raise ValidationError("segments 里每一项都要是对象")

        payload = dict(seg)
        if not payload.get("scene_id"):
            raw = payload.pop("scene_no", 0)
            try:
                no = int(raw)
            except (TypeError, ValueError):
                raise ValidationError(
                    "段要么给 scene_id，要么给场号 scene_no",
                    detail={"got": raw},
                ) from None
            sid = scene_ids.get(no)
            if sid is None:
                raise ValidationError(
                    f"第 {no} 场不存在，先在这一集的 scenes 里建出来",
                    detail={"valid_scene_no": sorted(scene_ids)},
                )
            payload["scene_id"] = sid
        else:
            payload.pop("scene_no", None)

        row = await storyboard_service.upsert_segment(session, user.id, project_id, payload)
        issues = camera_rules.validate_shots(row.shots, float(row.target_duration_s or 0))
        status = camera_rules.worst_severity(issues)
        row.qc_status = status
        seg_reports.append(
            {
                "segment_no": row.segment_no,
                "shots": len(row.shots),
                "target_duration_s": row.target_duration_s,
                "qc_status": status,
                "issues": [i.to_dict() for i in issues],
            }
        )
    await session.commit()

    coverage = await storyboard_service.beat_coverage(session, ep.id)

    canvas_info: dict[str, Any] | None = None
    if make_canvas:
        # 用 sync 而不是 canvas_from_episode：同一集重复产出时更新原来那张，
        # 否则每跑一遍就多一张同名画布，画布列表很快就没法看了
        canvas, report, created = await canvas_service.sync_canvas_from_episode(
            session, user, project_id, ep.id
        )
        canvas_info = {
            "id": canvas.id,
            "name": canvas.name,
            "node_count": canvas.node_count,
            "edge_count": canvas.edge_count,
            "head_revision": canvas.head_revision,
            "created": created,
            "added_nodes": len(report.get("added") or []),
            "updated_nodes": len(report.get("updated") or []),
            "deleted_nodes": len(report.get("deleted") or []),
        }

    return {
        "episode": episode_out(ep),
        "segments": seg_reports,
        "coverage": coverage,
        "canvas": canvas_info,
        "ready": bool(coverage.get("ready"))
        and all(s["qc_status"] != "error" for s in seg_reports),
    }


__all__ = ["produce_episode"]
