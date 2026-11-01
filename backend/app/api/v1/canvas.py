"""画布接口：CRUD、乐观锁保存、版本、导入、从分集生成、节点字典。

保存冲突（409）会把最新版本一并带回，前端能就地比较而不是干瞪眼。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.deps import CurrentUser, SessionDep
from app.domain import canvas_schema as cs
from app.domain import camera_rules
from app.domain.models.script import ScriptEpisode
from app.domain.services import canvas_service, project_service
from app.errors import NotFound, ValidationError
from app.logging import get_logger
from sqlalchemy import select

router = APIRouter(tags=["canvas"])
log = get_logger(__name__)


async def _with_prices(session: Any, canvas: Any) -> dict[str, Any]:
    prices = await canvas_service.price_map(session)
    data = canvas_service.canvas_out(canvas, with_doc=True)
    canvas_service.attach_estimate(data["doc"], prices)
    data["prices"] = prices
    return data


@router.get("/canvas-meta")
async def canvas_meta(user: CurrentUser) -> dict[str, Any]:
    """画布前端需要的全部字典：节点类型、端口类型、枚举、机位预设、默认值。"""
    return {
        "schema_version": cs.SCHEMA_VERSION,
        "node_kinds": [
            {
                "kind": k,
                "label": v["label"],
                "inputs": v["inputs"],
                "outputs": v["outputs"],
                "color": v["color"],
                "defaults": cs._default_data(k),
            }
            for k, v in cs.NODE_SPECS.items()
            if k != "unknown"
        ],
        "data_types": list(cs.DATA_TYPES),
        "video": {
            "resolutions": cs.VIDEO_RESOLUTIONS,
            "ratios": cs.VIDEO_RATIOS,
            "durations": cs.VIDEO_DURATIONS,
            "models": ["MiniMax-H3", "minimax-h3-lite"],
        },
        "image": {
            "models": sorted(cs._IMAGE_MODELS),
            "aspects": cs.VIDEO_RATIOS[1:],
        },
        "camera_presets": cs.CAMERA_PRESETS,
        "camera_enums": camera_rules.enum_payload(),
    }


@router.get("/projects/{project_id}/canvases")
async def list_canvases(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    rows = await canvas_service.list_canvases(session, user, project_id)
    return {"total": len(rows), "items": [canvas_service.canvas_out(c) for c in rows]}


@router.post("/projects/{project_id}/canvases", status_code=201)
async def create_canvas(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(default={})
) -> dict[str, Any]:
    canvas = await canvas_service.create_canvas(
        session,
        user,
        project_id,
        name=str(payload.get("name") or "画布"),
        doc=payload.get("doc"),
    )
    return await _with_prices(session, canvas)


@router.post("/projects/{project_id}/canvases/from-episode", status_code=201)
async def canvas_from_episode(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """把一集铺成画布：剧本节点 + 每段一个视频节点，自动连线。"""
    episode_id = str(payload.get("episode_id") or "").strip()
    if not episode_id:
        raise ValidationError("episode_id 不能为空")
    canvas, report = await canvas_service.canvas_from_episode(
        session, user, project_id, episode_id
    )
    data = await _with_prices(session, canvas)
    return {**data, "report": report}


@router.post("/projects/{project_id}/canvases/import", status_code=201)
async def import_canvas(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """导入画布 JSON。auto 会先按 ToonFlow 解析，失败再按通用格式。"""
    raw = payload.get("doc")
    if not isinstance(raw, dict):
        raise ValidationError("doc 必须是 JSON 对象", hint="把 .json 文件的内容读出来放这里")

    fmt = str(payload.get("format") or "auto")
    name = str(payload.get("name") or "")

    if fmt in ("auto", "toonflow") and raw.get("toonflowCanvas") is True:
        canvas, report = await canvas_service.import_toonflow(
            session, user, project_id, raw, name=name
        )
    else:
        doc, issues = cs.normalize_doc(raw)
        canvas = await canvas_service.create_canvas(
            session,
            user,
            project_id,
            name=name or "导入的画布",
            doc=doc,
            origin="import",
            note="import generic",
        )
        report = {"source": "generic", "warnings": issues, "nodes_out": len(doc["nodes"])}

    data = await _with_prices(session, canvas)
    return {**data, "report": report}


@router.get("/canvases/{canvas_id}")
async def get_canvas(canvas_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    canvas = await canvas_service.get_owned(session, user, canvas_id)
    return await _with_prices(session, canvas)


@router.put("/canvases/{canvas_id}")
async def save_canvas(
    canvas_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    doc = payload.get("doc")
    if not isinstance(doc, dict):
        raise ValidationError("doc 必须是 JSON 对象")
    canvas, issues = await canvas_service.save_canvas(
        session,
        user,
        canvas_id,
        doc=doc,
        base_revision=payload.get("base_revision"),
        note=str(payload.get("note") or ""),
    )
    data = await _with_prices(session, canvas)
    if issues:
        data["issues"] = issues
    return data


@router.delete("/canvases/{canvas_id}", status_code=204)
async def delete_canvas(canvas_id: str, user: CurrentUser, session: SessionDep) -> None:
    await canvas_service.delete_canvas(session, user, canvas_id)


@router.post("/canvases/{canvas_id}/ops")
async def canvas_ops(
    canvas_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """批量运维：加/改/删节点、连/断线。智能体与批量脚本共用这条路。"""
    ops = payload.get("ops")
    if not isinstance(ops, list):
        raise ValidationError("ops 必须是数组", hint="每项形如 {op:'add_node', kind:'text', data:{...}}")
    canvas, report = await canvas_service.apply_ops(
        session,
        user,
        canvas_id,
        ops,
        base_revision=payload.get("base_revision"),
        note=str(payload.get("note") or "ops"),
    )
    data = await _with_prices(session, canvas)
    return {**data, "report": report}


@router.post("/canvases/{canvas_id}/relayout")
async def canvas_relayout(
    canvas_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """按节点比例预设重排：剧本 / 段 / 设定图对齐到网格，其它节点原地不动。"""
    canvas, summary = await canvas_service.relayout_canvas(session, user, canvas_id)
    data = await _with_prices(session, canvas)
    return {**data, "report": summary}


@router.get("/canvases/{canvas_id}/stale")
async def canvas_stale(canvas_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    """这张画布相对所属剧集、设定、资产与分镜有没有过期。

    前端打开画布时调一次：stale=true 就显示「画布已过期 · 点此同步」。
    只算不写，用户没点“项目 → 画布”之前画布不会被改。
    """
    return await canvas_service.preview_episode_sync(session, user, canvas_id)


@router.post("/canvases/{canvas_id}/sync")
async def canvas_sync(
    canvas_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """双向同步剧集、资产与分镜。direction=to_canvas / to_project。"""
    direction = str(payload.get("direction") or "to_canvas")
    if direction == "to_project":
        canvas, report = await canvas_service.sync_project_from_canvas(
            session, user, canvas_id
        )
        data = await _with_prices(session, canvas)
        return {**data, "report": report, "created": False}
    if direction != "to_canvas":
        raise ValidationError("direction 只能是 to_canvas / to_project")

    if str(payload.get("scope") or "") == "project":
        canvas, report = await canvas_service.sync_canvas_from_project(
            session, user, canvas_id
        )
        data = await _with_prices(session, canvas)
        return {**data, "report": report, "created": False}

    canvas = await canvas_service.get_owned(session, user, canvas_id)
    doc = canvas.doc_json or {}
    requested_episode_id = str(payload.get("episode_id") or "").strip()
    episode_id = ""
    for n in doc.get("nodes") or []:
        eid = (n.get("data") or {}).get("episode_id")
        if eid:
            episode_id = str(eid)
            break
    if not episode_id and requested_episode_id:
        canvas, report = await canvas_service.bind_canvas_to_episode(
            session, user, canvas_id, requested_episode_id
        )
        data = await _with_prices(session, canvas)
        return {**data, "report": report, "created": False}
    if not episode_id:
        raise ValidationError(
            "这张画布不是从剧集铺出来的，没有可同步的源",
            hint="请选择一集绑定到当前画布",
        )
    if requested_episode_id and requested_episode_id != episode_id:
        raise ValidationError("这张画布已经绑定其他剧集，不能直接改绑")

    canvas, report, created = await canvas_service.sync_canvas_from_episode(
        session, user, canvas.project_id, episode_id
    )
    data = await _with_prices(session, canvas)
    return {**data, "report": report, "created": created}


@router.post("/projects/{project_id}/canvases/ensure")
async def ensure_canvas(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(default={})
) -> dict[str, Any]:
    """拿这个项目的画布：有就返回第一个，没有就建一张空的。

    给「让智能体搭」这条入口用 —— 前端的空状态不该逼用户先点一次才存在画布。
    """
    rows = await canvas_service.list_canvases(session, user, project_id)
    if rows:
        data = await _with_prices(session, rows[0])
        return {**data, "created": False}
    canvas = await canvas_service.create_canvas(
        session,
        user,
        project_id,
        name=str(payload.get("name") or "画布 1"),
        origin="blank",
        note="ensure",
    )
    data = await _with_prices(session, canvas)
    return {**data, "created": True}


@router.get("/canvases/{canvas_id}/versions")
async def list_versions(
    canvas_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    rows = await canvas_service.list_versions(session, user, canvas_id)
    return {"total": len(rows), "items": rows}


@router.get("/canvases/{canvas_id}/versions/{revision}")
async def get_version(
    canvas_id: str, revision: int, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    return await canvas_service.get_version(session, user, canvas_id, revision)


@router.post("/canvases/{canvas_id}/versions/{revision}/restore")
async def restore_version(
    canvas_id: str, revision: int, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    canvas = await canvas_service.restore_version(session, user, canvas_id, revision)
    return await _with_prices(session, canvas)


@router.get("/projects/{project_id}/episodes-for-canvas")
async def episodes_for_canvas(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """「从分集生成画布」的选择器数据。"""
    await project_service.get_project(session, user.id, project_id)
    rows = list(
        await session.scalars(
            select(ScriptEpisode)
            .where(ScriptEpisode.project_id == project_id)
            .order_by(ScriptEpisode.episode_no)
        )
    )
    return {
        "total": len(rows),
        "items": [
            {
                "id": e.id,
                "episode_no": e.episode_no,
                "title": e.title,
                "target_duration_s": e.target_duration_s,
            }
            for e in rows
        ],
    }


@router.get("/canvases/{canvas_id}/resolve-node/{node_id}")
async def resolve_node(
    canvas_id: str, node_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """节点「刷新」用：把绑定的段/资产最新状态取回来。"""
    canvas = await canvas_service.get_owned(session, user, canvas_id)
    doc = canvas.doc_json or {}
    node = next((n for n in doc.get("nodes") or [] if n.get("id") == node_id), None)
    if node is None:
        raise NotFound("节点不存在", detail={"node_id": node_id})

    data = node.get("data") or {}
    out: dict[str, Any] = {"node_id": node_id, "kind": node.get("kind")}

    if data.get("segment_id"):
        from app.domain.services import storyboard_service

        try:
            seg = await storyboard_service.get_segment(session, str(data["segment_id"]))
            out["segment"] = {
                "id": seg.id,
                "segment_no": seg.segment_no,
                "target_duration_s": float(seg.target_duration_s),
                "shots": len(seg.shots),
                "qc_status": seg.qc_status,
                "render_asset_id": seg.render_asset_id,
            }
        except NotFound:
            out["segment"] = None
            out["warning"] = "绑定的分镜段已被删除"

    if data.get("asset_id"):
        from app.domain.services import asset_service

        try:
            asset = await asset_service.get_asset(session, str(data["asset_id"]))
            raw, thumb = asset_service.signed_urls(asset)
            out["asset"] = {
                **asset_service.asset_out(asset, with_urls=False),
                "url": raw,
                "thumb_url": thumb,
            }
        except NotFound:
            out["asset"] = None
            out["warning"] = "绑定的素材已被删除"

    return out
