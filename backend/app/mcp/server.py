"""MCP server：把平台能力暴露给 WorkBuddy 连接器。

设计原则（见计划 §5.5）：
- 鉴权只认 PAT，继承用户积分与权限，无旁路
- 工具粒度按「一次落一整块」设计，不按字段拆
- 非法输入要返回可修复信息（合法枚举 + 就近建议），让 Agent 一轮改对
"""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from app.config import settings
from app.db.session import session_scope
from app.domain import camera_rules
from app.domain import catalog
from app.domain import locks as lock_defs
from app.domain import workflow_templates
from app.domain.models.user import AppUser
from app.domain.schemas.serialize import episode_out, segment_out
from app.domain.services import (
    asset_service,
    billing_service,
    canvas_service,
    generation_service,
    lock_service,
    project_service,
    script_service,
    skill_service,
    storyboard_service,
)
from app.errors import AppError
from app.mcp.auth import principal_from_context, to_error_payload

mcp = MCPServer(
    name="aidrama",
    title="AI 漫剧制作平台",
    version="0.1.0",
    instructions=(
        "AI 漫剧制作平台。用于把剧本落成结构化分镜并驱动出图/出视频。\n"
        "规则内核为 short-drama-director：七道前置锁未锁完不能建集建段；"
        "镜头机位限定在 get_camera_enums 返回的枚举内。\n"
        "写操作优先用 upsert_* 批量接口，避免逐字段调用。"
    ),
)

# 机位三要素（权威：short-drama-director/references/camera-specs-15rules.md）
SHOT_SIZE = ["全景", "中景", "中近景", "近景", "特写", "极微距特写ECU", "极宏观大远景EWS"]
CAMERA_VIEW = ["正面0°", "侧面90°", "斜角30-60°", "俯拍", "仰拍", "鸟瞰", "过肩"]
CAMERA_MOVE = ["固定", "跟拍跟镜", "急速推镜", "急速拉镜", "甩镜闪切", "命中定格HitStop"]


def _ok(**kwargs: Any) -> dict[str, Any]:
    return {"ok": True, **kwargs}


def _fail(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error": to_error_payload(exc)}


@mcp.tool()
async def whoami(ctx: Context) -> dict[str, Any]:
    """确认当前身份与额度：返回邮箱、角色、PAT 权限范围、可用积分。"""
    try:
        p = await principal_from_context(ctx)
    except AppError as exc:
        return _fail(exc)
    return _ok(
        user_id=p.user_id,
        email=p.email,
        display_name=p.display_name,
        role=p.role,
        scopes=list(p.scopes),
        available_points=p.available_points,
    )


@mcp.tool()
async def get_camera_enums() -> dict[str, Any]:
    """取机位三要素的合法枚举值。写分镜前先查，避免编造景别/视角/运镜。"""
    return _ok(
        shot_size=SHOT_SIZE,
        camera_view=CAMERA_VIEW,
        camera_move=CAMERA_MOVE,
        rules=[
            "中景/全景禁止 90° 侧面正拍，必须 30°–60° 斜角（近景与特写才允许 90°）",
            "严禁连续两镜同景别 + 同机位（景别阶梯跃迁）",
            "同运镜 ≤2s、同景别 ≤3s",
            "15s 内镜头切换 5–8 次",
        ],
    )


@mcp.tool()
async def list_projects(
    ctx: Context,
    limit: Annotated[int, Field(ge=1, le=100, description="返回条数")] = 20,
) -> dict[str, Any]:
    """列出当前用户的项目（含七道锁状态摘要）。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
    except AppError as exc:
        return _fail(exc)

    async with session_scope() as session:
        rows, total = await project_service.list_projects(
            session, p.user_id, limit=limit
        )
        items = [
            {
                "id": r.id,
                "name": r.name,
                "status": r.status,
                "lock_version": r.lock_version,
                "target_duration_s": r.target_duration_s,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    return _ok(total=total, items=items)


@mcp.tool()
async def list_workflow_templates() -> dict[str, Any]:
    """新建项目时可选的工作流起点（剧本三段链 / 图生视频 / 角色设定 / 空白）。"""
    return _ok(
        items=[
            *workflow_templates.describe(),
            {
                "key": workflow_templates.AGENT_MODE,
                "label": "让智能体搭",
                "hint": "建空画布，由 Agent 按需求铺节点",
                "desc": "建一张空画布，接着用 apply_canvas_ops 自己搭。",
                "node_count": 0,
            },
        ]
    )


@mcp.tool()
async def create_project(
    ctx: Context,
    name: Annotated[str, Field(min_length=1, max_length=128, description="项目名，如《回魂验骨》")],
    description: Annotated[str, Field(max_length=2000, description="一句话说明")] = "",
    target_duration_s: Annotated[
        int, Field(ge=0, le=7200, description="目标成片时长（秒），用于多段任务判定")
    ] = 0,
    episode_count: Annotated[
        int, Field(ge=0, le=999, description="计划集数（短剧排产用）；0 = 未设定")
    ] = 0,
    template: Annotated[
        str,
        Field(
            max_length=24,
            description="起点模板：storyboard（剧本→图→视频）/ image2video / character / blank / agent（空画布）",
            json_schema_extra={"enum": [*workflow_templates.TEMPLATE_ORDER, workflow_templates.AGENT_MODE]},
        ),
    ] = "storyboard",
    aspect_ratio: Annotated[
        str, Field(max_length=8, description="画幅：9:16 / 16:9 / 21:9（写进 B 锁）")
    ] = "9:16",
    segment_duration: Annotated[
        int, Field(ge=4, le=30, description="单段时长（秒），写进模板里的视频节点")
    ] = 5,
) -> dict[str, Any]:
    """新建项目，并按起点模板把画布一起铺好。

    返回 canvas_id —— 直接就是能打开、能继续改的那张图，不用再单独建画布。
    status=draft：七道锁未锁完之前不能建集建段，但画布可以先随便用。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("write")
    except AppError as exc:
        return _fail(exc)

    async with session_scope() as session:
        user = await session.get(AppUser, p.user_id)
        if user is None:
            return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
        project = await project_service.create_project(
            session,
            p.user_id,
            name=name,
            description=description,
            target_duration_s=target_duration_s,
            episode_count=episode_count,
            locks_prefill={"aspect_ratio": aspect_ratio},
        )
        canvas = None
        if template != workflow_templates.AGENT_MODE:
            doc, label = workflow_templates.build_doc(
                template, aspect_ratio=aspect_ratio, segment_duration=segment_duration
            )
            canvas = await canvas_service.create_canvas(
                session,
                user,
                project.id,
                name=label,
                doc=doc,
                origin="template",
                note=f"mcp template:{template}",
            )

    return _ok(
        id=project.id,
        name=project.name,
        status=project.status,
        aspect_ratio=aspect_ratio,
        template=template,
        episode_count=project.episode_count,
        canvas_id=canvas.id if canvas else None,
        node_count=canvas.node_count if canvas else 0,
        next_step=(
            "画布已铺好，可用 get_canvas 看节点、apply_canvas_ops 改结构"
            if canvas
            else "画布是空的：用 ensure_canvas 建一张，再用 apply_canvas_ops 铺节点"
        ),
    )


@mcp.tool()
async def get_lock_definitions() -> dict[str, Any]:
    """取七道前置锁的定义与合法取值。写 set_locks 前先查，避免编造取值。"""
    return _ok(
        definitions=lock_defs.definitions(),
        segment_max_seconds=lock_defs.SEGMENT_MAX_SECONDS,
        multi_segment_rule="目标成片时长 ÷ A锁单段上限 > 1 即多段任务，此时 D 锁必填",
    )


@mcp.tool()
async def get_locks(project_id: str, ctx: Context) -> dict[str, Any]:
    """查看项目的七锁状态：已填、必填、还缺哪些、是否多段任务。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            state = await lock_service.get_state(session, p.user_id, project_id)
    except AppError as exc:
        return _fail(exc)
    return _ok(**{k: v for k, v in state.items() if k != "definitions"})


@mcp.tool()
async def set_locks(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    locks: Annotated[
        dict[str, str],
        Field(
            description=(
                "锁 key → 取值。key: track/source/model_version/aspect_ratio/"
                "delivery/splice_mode/style_lock。取值用 get_lock_definitions 查"
            )
        ),
    ],
    target_duration_s: Annotated[
        int | None, Field(ge=0, le=7200, description="顺带更新目标成片时长（秒）")
    ] = None,
) -> dict[str, Any]:
    """提交七道前置锁并冻结项目。缺项会被拒绝并列出缺失清单与合法取值。"""
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            state = await lock_service.set_locks(
                session, p.user_id, project_id, locks, target_duration_s=target_duration_s
            )
    except AppError as exc:
        return _fail(exc)
    return _ok(**{k: v for k, v in state.items() if k != "definitions"})


# ============ 剧本层 ============


@mcp.tool()
async def list_episodes(project_id: str, ctx: Context) -> dict[str, Any]:
    """列出某项目的分集（不含场与节拍，用于定位）。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            rows = await script_service.list_episodes(session, project_id)
            items = [episode_out(e, with_scenes=False) for e in rows]
    except AppError as exc:
        return _fail(exc)
    return _ok(total=len(items), items=items)


@mcp.tool()
async def get_episode(episode_id: str, ctx: Context) -> dict[str, Any]:
    """取整集完整结构：场 + 节拍。写分镜前先读它拿 beat_no。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            episode = await script_service.get_episode_detail(session, "", episode_id)
            data = episode_out(episode)
    except AppError as exc:
        return _fail(exc)
    return _ok(episode=data)


@mcp.tool()
async def upsert_episode(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    episode: Annotated[
        dict[str, Any],
        Field(
            description=(
                "整集：{episode_no, title, logline, target_duration_s, "
                "cast:[{name, role, desc}], props:[{name, desc, scene_no}], "
                "scenes:[{scene_no, location, time_of_day, int_ext, dramatic_goal, "
                "power_geometry, characters:[], beats:[{beat_no, kind, characters, "
                "dialogue, action, tone, est_seconds}]}]}。按集/场/节拍号幂等覆盖。\n"
                "cast / props 决定画布上会不会自动长出角色图、场景图、道具图 —— "
                "只写 characters 里的名字是不够的，desc 要具体到能出图。\n"
                "只传 cast/props 而不传 scenes 时，场与节拍保持原样。"
            )
        ),
    ],
) -> dict[str, Any]:
    """整集批量写入（含角色/道具设定、场与节拍）。一次落一整块，不要逐条调。"""
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            ep = await script_service.upsert_episode(session, p.user_id, project_id, episode)
            data = episode_out(ep)
    except AppError as exc:
        return _fail(exc)
    return _ok(
        episode=data,
        summary={
            "scenes": len(data["scenes"]),
            "beats": data["beat_total"],
            "est_seconds": data["est_seconds"],
        },
    )


# ============ 分镜层 ============


@mcp.tool()
async def upsert_segment(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    segment: Annotated[
        dict[str, Any],
        Field(
            description=(
                "整段：{scene_id, segment_no, beat_start, beat_end, target_duration_s, "
                "shots:[{shot_no, beat_start, beat_end, duration_s, shot_size, "
                "camera_view, camera_move, anchor_character, action, sound, dialogue, "
                "tone, light}]}。机位取值必须来自 get_camera_enums。"
            )
        ),
    ],
) -> dict[str, Any]:
    """整段批量写入：段头 + 全部镜头一次落库，末尾带段级质检结果。"""
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            seg = await storyboard_service.upsert_segment(
                session, p.user_id, project_id, segment
            )
            data = segment_out(seg)
            issues = camera_rules.validate_shots(seg.shots, float(seg.target_duration_s))
            status = camera_rules.worst_severity(issues)
            seg.qc_status = status
            await session.commit()
    except AppError as exc:
        return _fail(exc)
    return _ok(
        segment=data,
        qc_status=status,
        issues=[i.to_dict() for i in issues],
    )


@mcp.tool()
async def set_shot_camera(
    ctx: Context,
    shot_id: Annotated[str, Field(description="镜头 ID")],
    shot_size: Annotated[str | None, Field(description="景别，见 get_camera_enums")] = None,
    camera_view: Annotated[str | None, Field(description="视角角度，见 get_camera_enums")] = None,
    camera_move: Annotated[str | None, Field(description="运镜，见 get_camera_enums")] = None,
) -> dict[str, Any]:
    """单镜机位修正。改完立刻回该段质检结果。"""
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            result = await storyboard_service.set_shot_camera(
                session,
                shot_id,
                shot_size=shot_size,
                camera_view=camera_view,
                camera_move=camera_move,
            )
    except AppError as exc:
        return _fail(exc)
    return _ok(**result)


@mcp.tool()
async def get_beat_coverage(
    ctx: Context, episode_id: Annotated[str, Field(description="分集 ID")]
) -> dict[str, Any]:
    """节拍覆盖对账：每场哪些节拍没被镜头认领、哪些被重复认领。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            data = await storyboard_service.beat_coverage(session, episode_id)
    except AppError as exc:
        return _fail(exc)
    return _ok(**data)


@mcp.tool()
async def compile_seven_seg(
    ctx: Context, segment_id: Annotated[str, Field(description="段 ID")]
) -> dict[str, Any]:
    """编译七段式投喂稿，返回正文、字数、分栏预算与门禁问题。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            data = await storyboard_service.compile_segment(session, p.user_id, segment_id)
    except AppError as exc:
        return _fail(exc)
    return _ok(**data)


@mcp.tool()
async def run_qc(
    ctx: Context, segment_id: Annotated[str, Field(description="段 ID")]
) -> dict[str, Any]:
    """机位质检（M1~M7）。改完镜头后跑一次确认没有新的违规。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            data = await storyboard_service.qc_segment(session, segment_id)
    except AppError as exc:
        return _fail(exc)
    return _ok(**data)


# ============ 资产与生成 ============


def _abs_url(path: str | None) -> str | None:
    if not path:
        return None
    if path.startswith("http"):
        return path
    return f"http://{settings.app_host}:{settings.app_port}{path}"


@mcp.tool()
async def list_assets(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    kind: Annotated[str | None, Field(description="image / video / audio / text")] = None,
    role: Annotated[
        str | None,
        Field(description="character / scene / prop / keyframe / segment_video / bgm / other"),
    ] = None,
    anchor_code: Annotated[str | None, Field(description="锚点，如 @CHR-001")] = None,
    limit: Annotated[int, Field(description="最多返回条数", ge=1, le=100)] = 30,
) -> dict[str, Any]:
    """列出项目素材。出图前先查有没有可复用的角色/场景图当参考图。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            rows, total = await asset_service.list_assets(
                session,
                project_id,
                kind=kind,
                role=role,
                anchor_code=anchor_code,
                limit=limit,
            )
            items = [
                {
                    "id": a.id,
                    "name": a.name,
                    "kind": a.kind,
                    "role": a.role,
                    "anchor_code": a.anchor_code,
                    "width": a.width,
                    "height": a.height,
                    "target_kind": a.target_kind,
                    "target_id": a.target_id,
                    "url": _abs_url(asset_service.signed_urls(a)[0]),
                }
                for a in rows
            ]
    except AppError as exc:
        return _fail(exc)
    return _ok(total=total, shown=len(items), items=items)


@mcp.tool()
async def run_image(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    prompt: Annotated[
        str,
        Field(
            description=(
                "画面提示词。写「景别 + 主体 + 动作 + 光线 + 风格」，不要写台词与剧情。"
                "上限 7000 字符。"
            )
        ),
    ],
    model: Annotated[
        str | None, Field(description="模型名，默认 gpt-image-2；列出见 list_models")
    ] = None,
    aspect_ratio: Annotated[
        str | None, Field(description="画幅，默认 9:16（竖屏短剧）")
    ] = None,
    target_kind: Annotated[
        str | None,
        Field(description="挂到哪：shot（分镜图，会自动回写 shot.keyframe_asset_id）/ project"),
    ] = None,
    target_id: Annotated[str | None, Field(description="目标对象 ID（shot id 等）")] = None,
    reference_asset_ids: Annotated[
        list[str] | None, Field(description="参考图资产 ID（最多 8 张），传了就是图生图")
    ] = None,
    force: Annotated[
        bool, Field(description="true 表示强制重出，绕开 60 秒幂等窗口")
    ] = False,
) -> dict[str, Any]:
    """提交一次图片生成，立刻返回任务 ID。之后用 get_task 轮询。

    扣的是当前 PAT 对应用户的积分，预占在前、结算在后；失败会自动退回。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("generate")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}

            task = await generation_service.submit_image(
                session,
                user,
                project_id,
                prompt=prompt,
                model=model,
                aspect_ratio=aspect_ratio,
                reference_asset_ids=reference_asset_ids or [],
                target_kind=target_kind,
                target_id=target_id,
                force=force,
                created_via="mcp",
            )
            balance = await billing_service.balance(session, p.user_id)
            data = generation_service.task_out(task)
    except AppError as exc:
        return _fail(exc)
    return _ok(
        task={k: data[k] for k in (
            "id", "status", "model", "provider", "points_estimated",
            "target_kind", "target_id", "created_at",
        )},
        balance=balance,
        next_step=f"用 get_task(task_id='{data['id']}') 轮询状态；succeeded 后返回 asset_url",
    )


@mcp.tool()
async def get_task(
    ctx: Context, task_id: Annotated[str, Field(description="生成任务 ID")]
) -> dict[str, Any]:
    """查询生成任务状态。成功时返回可直接嵌入的图片地址。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            task = await generation_service.get_owned_task(session, user, task_id)
            raw = thumb = None
            if task.asset_id:
                try:
                    asset = await asset_service.get_asset(session, task.asset_id)
                    raw, thumb = asset_service.signed_urls(asset)
                except AppError:
                    pass
            data = generation_service.task_out(
                task, asset_url=_abs_url(raw), thumb_url=_abs_url(thumb)
            )
    except AppError as exc:
        return _fail(exc)

    hint = None
    if data["status"] in ("queued", "submitted", "running"):
        hint = "还在跑，等 3~5 秒再查一次"
    elif data["status"] == "failed":
        hint = "已退回预占积分，可直接重新提交"
    return _ok(task=data, hint=hint)


@mcp.tool()
async def list_generations(
    ctx: Context,
    project_id: Annotated[str | None, Field(description="项目 ID，不传则查全部")] = None,
    status: Annotated[
        str | None, Field(description="queued / submitted / running / succeeded / failed / cancelled")
    ] = None,
    limit: Annotated[int, Field(description="最多返回条数", ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """列出生成任务，用于确认哪些镜头已经出过图。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            tasks = await generation_service.list_tasks(
                session, user, project_id, status=status, limit=limit
            )
            items = []
            for t in tasks:
                raw = None
                if t.asset_id:
                    try:
                        asset = await asset_service.get_asset(session, t.asset_id)
                        raw = _abs_url(asset_service.signed_urls(asset)[0])
                    except AppError:
                        pass
                items.append(
                    {
                        "id": t.id,
                        "status": t.status,
                        "model": t.model,
                        "target_kind": t.target_kind,
                        "target_id": t.target_id,
                        "prompt": t.prompt[:80],
                        "points_estimated": t.points_estimated,
                        "asset_url": raw,
                        "created_at": t.created_at.isoformat(),
                    }
                )
    except AppError as exc:
        return _fail(exc)
    return _ok(total=len(items), items=items)


@mcp.tool()
async def get_models(ctx: Context) -> dict[str, Any]:
    """列出可用的图片模型、支持的画幅与单价（点/张）。出图前先看这个选档位。"""
    try:
        await principal_from_context(ctx)
    except AppError as exc:
        return _fail(exc)
    cat = catalog.public_catalog()
    return _ok(
        image_models=cat["image"],
        default_model=cat["default_model"],
        note="未配置 XIBAPI_API_KEY 时只有 mock 模型可用，出的是占位图",
    )


@mcp.tool()
async def list_segments(
    ctx: Context,
    episode_id: Annotated[str | None, Field(description="分集 ID（与 scene_id 二选一）")] = None,
    scene_id: Annotated[str | None, Field(description="场 ID（与 episode_id 二选一）")] = None,
) -> dict[str, Any]:
    """列出分镜段与镜头，返回 shot_id 与机位。

    出分镜图前必须先调这个拿到 shot_id，否则 run_image 的 target_id 无从填写。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        if not episode_id and not scene_id:
            return {
                "ok": False,
                "error": {
                    "code": "validation_error",
                    "message": "必须提供 episode_id 或 scene_id 之一",
                    "hint": "先用 list_episodes(project_id) 拿 episode_id",
                },
            }
        async with session_scope() as session:
            rows = (
                await storyboard_service.list_segments_by_episode(session, episode_id)
                if episode_id
                else await storyboard_service.list_segments(session, scene_id or "")
            )
            items = [segment_out(s) for s in rows]
    except AppError as exc:
        return _fail(exc)

    total_shots = sum(len(x["shots"]) for x in items)
    missing_keyframe = [
        {"shot_id": sh["id"], "segment_no": x["segment_no"], "shot_no": sh["shot_no"]}
        for x in items
        for sh in x["shots"]
        if not sh["keyframe_asset_id"]
    ]
    return _ok(
        total_segments=len(items),
        total_shots=total_shots,
        shots_without_image=len(missing_keyframe),
        pending_shots=missing_keyframe[:20],
        items=items,
    )


@mcp.tool()
async def run_video(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    prompt: Annotated[
        str,
        Field(
            description=(
                "视频提示词。H3 建议 350~500 词写满 15s 段；"
                "写「景别/运镜 → 主体动作 → 光线氛围 → 声音」，7000 字符封顶"
            )
        ),
    ],
    segment_id: Annotated[
        str | None,
        Field(description="绑定的分镜段 ID（用 list_segments 取）。传了会自动回写段的成片"),
    ] = None,
    resolution: Annotated[
        str, Field(description="480P / 768P / 1080P / 2K / 4K（区分大小写）")
    ] = "768P",
    duration: Annotated[int, Field(description="H3 时长秒数：4/5/6/8/10/12/15", ge=4, le=15)] = 5,
    ratio: Annotated[str, Field(description="画幅，默认 9:16 竖屏")] = "9:16",
    model: Annotated[str | None, Field(description="MiniMax-H3 或 minimax-h3-lite")] = None,
    first_frame_asset_id: Annotated[
        str | None, Field(description="首帧图资产 ID（承接上一段末帧时用）")
    ] = None,
    last_frame_asset_id: Annotated[str | None, Field(description="尾帧图资产 ID")] = None,
    reference_asset_ids: Annotated[
        list[str] | None, Field(description="参考图资产 ID（锁角色），与首尾帧互斥")
    ] = None,
    force: Annotated[bool, Field(description="强制重出，绕开幂等窗口")] = False,
) -> dict[str, Any]:
    """提交一段视频生成。按「单价/秒 × 时长」预占积分，失败自动全额退回。

    首尾帧与参考素材**不能混用**：要承接就传帧，要锁角色就传参考图。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("generate")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}

            task = await generation_service.submit_video(
                session,
                user,
                project_id,
                prompt=prompt,
                model=model,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                segment_id=segment_id,
                first_frame_asset_id=first_frame_asset_id,
                last_frame_asset_id=last_frame_asset_id,
                reference_asset_ids=reference_asset_ids or [],
                created_via="mcp",
                force=force,
            )
            balance = await billing_service.balance(session, p.user_id)
            data = generation_service.task_out(task)
    except AppError as exc:
        return _fail(exc)

    return _ok(
        task={
            "id": data["id"],
            "status": data["status"],
            "kind": "video",
            "model": data["model"],
            "resolution": data["params"].get("resolution"),
            "duration": data["params"].get("duration"),
            "points_estimated": data["points_estimated"],
            "segment_id": data["target_id"],
        },
        balance=balance,
        next_step=(
            f"用 get_task(task_id='{data['id']}') 轮询；"
            "视频通常 1~5 分钟，失败会自动退回预占积分"
        ),
    )


# ============ 技能 ============


@mcp.tool()
async def list_skills(
    ctx: Context,
    project_id: Annotated[
        str | None, Field(description="项目 ID。传了就同时返回该项目的绑定状态")
    ] = None,
) -> dict[str, Any]:
    """列出平台已装的技能；传 project_id 还会标出哪些已绑到该项目。

    技能正文不会整份返回 —— 用 read_skill_file 按章节读、search_skill 检索。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            rows = await skill_service.list_skills(session)
            items = [
                {
                    "id": s.id,
                    "name": s.name,
                    "version": s.version,
                    "display_name": s.display_name,
                    "summary": s.description[:220],
                    "enabled": s.enabled,
                    "references": (s.manifest_json or {}).get("stats", {}).get("references", 0),
                    "scripts": (s.manifest_json or {}).get("stats", {}).get("scripts", 0),
                }
                for s in rows
            ]
            bound: list[str] = []
            if project_id:
                bindings = await skill_service.list_bindings(session, project_id)
                bound = [b["name"] for b in bindings]
    except AppError as exc:
        return _fail(exc)

    for it in items:
        it["bound_to_project"] = it["name"] in bound if project_id else None
    return _ok(
        total=len(items),
        items=items,
        bound=bound,
        next_step="要读具体内容：read_skill_file(skill, section='章节标题') 或 search_skill(skill, keyword)",
    )


@mcp.tool()
async def bind_skill(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    skill_name: Annotated[str, Field(description="技能名，如 short-drama-director")],
) -> dict[str, Any]:
    """把技能绑到项目。绑定后该项目的内置 Agent 才会加载它。"""
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            await project_service.get_project(session, p.user_id, project_id)
            skill = await skill_service.get_skill_by_name(session, skill_name)
            priority = 10 if "director" in skill.name else 100
            await skill_service.bind(
                session, project_id, skill.id, bound_by=p.user_id, priority=priority
            )
            items = await skill_service.list_bindings(session, project_id)
    except AppError as exc:
        return _fail(exc)
    return _ok(
        bound=[x["name"] for x in items],
        message=f"{skill_name} 已绑定，内置 Agent 下次对话就会加载它",
    )


@mcp.tool()
async def read_skill_file(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID（决定能用哪些技能）")],
    skill: Annotated[str, Field(description="技能名")],
    section: Annotated[
        str | None, Field(description="章节标题（可只写关键词），只读这一章。推荐用法")
    ] = None,
    path: Annotated[
        str | None, Field(description="技能内文件相对路径，如 references/h3-adapter.md")
    ] = None,
    max_chars: Annotated[int, Field(description="最多返回字符数，默认 12000")] = 12000,
) -> dict[str, Any]:
    """读技能内容。优先用 section 只读需要的那一章，别整份读。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            bundles = await skill_service.bundles_for_project(session, project_id)
            target = next((b for b in bundles if b.name == skill), None)
            if target is None:
                return {
                    "ok": False,
                    "error": {
                        "code": "skill_not_bound",
                        "message": f"技能 `{skill}` 未绑定到该项目",
                        "bound": [b.name for b in bundles],
                        "hint": f"先调 bind_skill(project_id='{project_id}', skill_name='{skill}')",
                    },
                }
            data = skill_service.read_skill_file(
                target, path=path, section=section, max_chars=max_chars
            )
    except AppError as exc:
        return _fail(exc)
    return _ok(**data)


@mcp.tool()
async def search_skill(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    skill: Annotated[str, Field(description="技能名")],
    keyword: Annotated[str, Field(description="中文关键词，如「90 度」「段缝」「字数」")],
) -> dict[str, Any]:
    """在技能正文与全部参考文件里搜关键词，返回命中行与所属章节。

    找不到某条规则在哪时用它 —— 比通读整份技能省得多。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            bundles = await skill_service.bundles_for_project(session, project_id)
            target = next((b for b in bundles if b.name == skill), None)
            if target is None:
                return {
                    "ok": False,
                    "error": {
                        "code": "skill_not_bound",
                        "message": f"技能 `{skill}` 未绑定到该项目",
                        "bound": [b.name for b in bundles],
                    },
                }
            data = skill_service.search_skill(target, keyword)
    except AppError as exc:
        return _fail(exc)
    return _ok(**data)


# ============ 画布 ============


@mcp.tool()
async def list_canvases(
    ctx: Context, project_id: Annotated[str, Field(description="项目 ID")]
) -> dict[str, Any]:
    """列出项目的画布（名称、版本、节点数）。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            rows = await canvas_service.list_canvases(session, user, project_id)
            items = [
                {
                    "id": c.id,
                    "name": c.name,
                    "head_revision": c.head_revision,
                    "node_count": c.node_count,
                    "edge_count": c.edge_count,
                    "origin": c.origin,
                    "updated_at": c.updated_at.isoformat(),
                }
                for c in rows
            ]
    except AppError as exc:
        return _fail(exc)
    return _ok(total=len(items), items=items)


@mcp.tool()
async def canvas_from_episode(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    episode_id: Annotated[str, Field(description="分集 ID，用 list_episodes 取")],
    mode: Annotated[
        str,
        Field(description="sync=这一集已有画布就原地更新（默认）；new=总是另建一张"),
    ] = "sync",
    with_settings: Annotated[
        bool,
        Field(
            description=(
                "是否铺角色 / 场景 / 道具的参考图节点（默认 true）。"
                "画布按剧本的 cast / props 各生成一张图并排在主链上方"
            )
        ),
    ] = True,
    wire_settings: Annotated[
        bool,
        Field(description="是否把参考图连到相关段（默认 false：9 张素材能拉出 26 条线，画布会糊）"),
    ] = False,
) -> dict[str, Any]:
    """把一集铺成画布：剧本节点 + 每段一个视频节点 + 角色/场景/道具参考图。

    用户说「把这一集铺到画布上」「改完分镜把画布更新一下」都用它。
    默认 sync：同一集重复调用更新原来那张 —— 已有节点保持原位，只更新参数；
    新出现的段补节点，库里删掉的段同步删节点。不会堆出多张同名画布。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        if mode not in ("sync", "new"):
            return {
                "ok": False,
                "error": {
                    "code": "validation_error",
                    "message": "mode 只能是 sync 或 new",
                    "valid_values": ["sync", "new"],
                },
            }
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            if mode == "new":
                canvas, report = await canvas_service.canvas_from_episode(
                    session,
                    user,
                    project_id,
                    episode_id,
                    with_settings=with_settings,
                    wire_settings=wire_settings,
                )
                created = True
            else:
                canvas, report, created = await canvas_service.sync_canvas_from_episode(
                    session,
                    user,
                    project_id,
                    episode_id,
                    with_settings=with_settings,
                    wire_settings=wire_settings,
                )
            items = {
                "id": canvas.id,
                "name": canvas.name,
                "head_revision": canvas.head_revision,
                "node_count": canvas.node_count,
                "edge_count": canvas.edge_count,
            }
    except AppError as exc:
        return _fail(exc)
    return _ok(
        canvas=items,
        report=report,
        created=created,
        next_step=(
            "新建了一张画布" if created else "已就地更新，节点位置保持不变"
        )
        + f"，打开 /projects/{project_id}/canvas 即可看到并继续编辑",
    )


@mcp.tool()
async def produce_episode(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID。七道锁必须已锁完（set_locks）")],
    episode: Annotated[
        dict[str, Any],
        Field(
            description=(
                "整集：{episode_no, title, logline, target_duration_s, scenes:[{scene_no, location, "
                "time_of_day, int_ext, dramatic_goal, power_geometry, characters:[], beats:[{beat_no, "
                "kind(action|dialogue|emotion), characters, dialogue, action, tone, est_seconds}]}]}"
            )
        ),
    ],
    segments: Annotated[
        list[dict[str, Any]] | None,
        Field(
            description=(
                "分镜段数组，可以只给场号 scene_no（不必知道 scene_id）：{scene_no, segment_no, "
                "beat_start, beat_end, target_duration_s, shots:[{shot_no, beat_start, beat_end, "
                "duration_s, shot_size, camera_view, camera_move, anchor_character, action, sound, "
                "dialogue, tone, light}]}"
            )
        ),
    ] = None,
    make_canvas: Annotated[bool, Field(description="是否顺手铺成画布节点，默认 true")] = True,
) -> dict[str, Any]:
    """一条龙：写剧本 + 切分镜 + 铺画布，一次调用完成一整集。

    这是「一句话 → 剧本 → 剧集 → 分镜 → 节点」的唯一入口，别拆成三次调用。

    三条硬规则（违反了会被拒或 ready=false）：
    1. 项目七道锁必须先锁完，否则报 project_not_locked。
    2. 每个节拍必须被**恰好一个**镜头认领 —— 也就是镜头数与节拍数一一对应，
       一镜跨多拍或两镜抢一拍都会进 coverage.conflicts。
    3. 机位三要素只能取 get_camera_enums 的枚举值。

    返回里的 ready=true 表示这一集剧本、分镜、画布都齐了，可以直接进生成。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        from app.domain.services import production_service

        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            data = await production_service.produce_episode(
                session,
                user,
                project_id,
                episode=episode,
                segments=segments,
                make_canvas=make_canvas,
            )
    except AppError as exc:
        return _fail(exc)

    canvas = data.get("canvas") or {}
    return _ok(
        **data,
        next_step=(
            f"打开 /projects/{project_id}/canvas 就能看到，"
            f"画布 {canvas.get('node_count', 0)} 个节点"
            if canvas
            else "画布没铺（make_canvas=false），需要时再调 canvas_from_episode"
        ),
    )


@mcp.tool()
async def get_canvas(
    ctx: Context,
    canvas_id: Annotated[str, Field(description="画布 ID；与 project_id 二选一")] = "",
    project_id: Annotated[str, Field(description="项目 ID，不传 canvas_id 时取该项目第一张")] = "",
) -> dict[str, Any]:
    """读画布：节点（id / 种类 / 摘要 / 坐标）、连线、版本号。

    改画布之前先调它 —— apply_canvas_ops 里 update/delete/connect 都要准确的节点 id。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            if canvas_id:
                canvas = await canvas_service.get_owned(session, user, canvas_id)
            else:
                rows = await canvas_service.list_canvases(session, user, project_id)
                if not rows:
                    return {
                        "ok": False,
                        "error": {
                            "code": "canvas_not_found",
                            "message": "这个项目还没有画布",
                            "hint": "先 ensure_canvas 建一张（或 create_project 时带 template）",
                        },
                    }
                canvas = rows[0]
            data = canvas_service.canvas_brief(canvas)
    except AppError as exc:
        return _fail(exc)
    return _ok(**data, project_id=project_id)


@mcp.tool()
async def ensure_canvas(
    ctx: Context,
    project_id: Annotated[str, Field(description="项目 ID")],
    name: Annotated[str, Field(max_length=128, description="画布名")] = "画布 1",
    force_new: Annotated[bool, Field(description="true 时总是新建一张")] = False,
) -> dict[str, Any]:
    """确保项目里有画布：有就返回第一张，没有就建一张空的。"""
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            created = False
            rows = [] if force_new else await canvas_service.list_canvases(session, user, project_id)
            if rows:
                canvas = rows[0]
            else:
                canvas = await canvas_service.create_canvas(
                    session, user, project_id, name=name, origin="mcp", note="mcp ensure"
                )
                created = True
            brief = canvas_service.canvas_brief(canvas)
    except AppError as exc:
        return _fail(exc)
    return _ok(created=created, **brief)


@mcp.tool()
async def apply_canvas_ops(
    ctx: Context,
    canvas_id: Annotated[str, Field(description="画布 ID，用 get_canvas / list_canvases 取")],
    ops: Annotated[
        list[dict[str, Any]],
        Field(
            description=(
                "运维列表，按顺序执行。一条链一次提交：add_node × N + connect × (N-1)。"
                "每项 {op, ...}：\n"
                "add_node: kind(text/image/video/compose/agent) + data + 可选 id / after / x / y\n"
                "update_node: id + data（部分字段合并）/ position\n"
                "delete_node: id（相关连线一并删除）\n"
                "connect: source + target（+ 可选 source_type）\n"
                "disconnect: edge_id 或 source+target"
            )
        ),
    ],
    base_revision: Annotated[
        int | None, Field(description="可选。传了会校验版本，冲突时返回最新 revision")
    ] = None,
    note: Annotated[str, Field(max_length=160, description="版本备注，写进画布历史")] = "mcp",
) -> dict[str, Any]:
    """在画布上批量增删改连（节点工作流的唯一写入口）。

    - 不传坐标会自动排到右边一列；传 `after=上一个节点 id` 就贴在它右侧。
    - 节点参数：text{title,content}、image{prompt,model,aspect_ratio}、
      video{prompt,model,resolution,ratio,duration}。
    - 素材节点只能用已有 asset_id（先 list_assets），不要自己编。
    """
    try:
        p = await principal_from_context(ctx)
        p.require("write")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            canvas, report = await canvas_service.apply_ops(
                session, user, canvas_id, ops, base_revision=base_revision, note=note
            )
            data = {
                "canvas_id": canvas.id,
                "name": canvas.name,
                "revision": canvas.head_revision,
                "node_count": canvas.node_count,
                "edge_count": canvas.edge_count,
            }
    except AppError as exc:
        return _fail(exc)
    return _ok(canvas=data, **report)


@mcp.tool()
async def get_canvas_doc(
    ctx: Context,
    canvas_id: Annotated[str, Field(description="画布 ID")],
) -> dict[str, Any]:
    """取画布原始 JSON（节点 + 连线 + viewport）。要整份导出或做结构分析时用。"""
    try:
        p = await principal_from_context(ctx)
        p.require("read")
        async with session_scope() as session:
            user = await session.get(AppUser, p.user_id)
            if user is None:
                return {"ok": False, "error": {"code": "user_not_found", "message": "用户不存在"}}
            canvas = await canvas_service.get_owned(session, user, canvas_id)
            doc = canvas.doc_json or {}
    except AppError as exc:
        return _fail(exc)
    return _ok(
        canvas_id=canvas.id,
        revision=canvas.head_revision,
        doc=doc,
        url=f"{settings.app_host.rstrip('/')}/projects/{canvas.project_id}/canvas",
    )
