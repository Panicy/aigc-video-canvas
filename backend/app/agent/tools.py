"""Agent 工具集：把平台能力暴露给 LLM 的 function calling。

设计原则（都是踩过坑总结的）：

1. **一次落一整块**。Agent 拿到技能产出的是整集剧本 / 整段分镜，
   如果只有 `create_beat` 这种原子工具，它得调几十次、慢且易漏。
2. **错误要可修复**。机位填了非法组合时，错误里必须带合法枚举，
   否则模型会反复试错烧上下文。
3. **出图同步等**。图片一般 10~30 秒，同步等到结果再返回，
   Agent 一次调用就能拿到 asset_url，不用来回轮询。
   视频要几分钟，只返回 task_id。
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.session import session_scope
from app.domain import camera_rules, catalog
from app.domain.models.user import AppUser
from app.domain.schemas.serialize import episode_out, segment_out
from app.domain.services import (
    asset_service,
    billing_service,
    generation_service,
    project_service,
    script_service,
    skill_service,
    storyboard_service,
)
from app.errors import AppError
from app.logging import get_logger
from app.skills.disclosure import SkillBundle

log = get_logger(__name__)

IMAGE_WAIT_S = 90
POLL_INTERVAL_S = 2.0


def _abs_url(path: str | None) -> str | None:
    if not path:
        return None
    if path.startswith("http"):
        return path
    return f"http://{settings.app_host}:{settings.app_port}{path}"


def _tool(name: str, desc: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


_EPISODE_SCHEMA = {
    "type": "object",
    "description": "整集内容",
    "properties": {
        "episode_no": {"type": "integer", "description": "集号，从 1 开始"},
        "title": {"type": "string", "description": "集标题"},
        "logline": {"type": "string", "description": "一句话梗概"},
        "target_duration_s": {"type": "integer", "description": "本集目标时长（秒）"},
        "cast": {
            "type": "array",
            "description": (
                "角色设定。写剧本时**必须一并给**：画布要按它铺「角色三视图」节点，"
                "只写名字出不了图。每个出场角色一条。"
            ),
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "角色名，和 scenes 里的 characters 一致"},
                    "role": {"type": "string", "description": "身份定位，如「主角 · 仵作学徒」"},
                    "desc": {
                        "type": "string",
                        "description": "外貌与服装：年龄、发型、衣色、体型、标志性特征（疤/痣/饰物）、气质。写具体，不要写「帅气」这种空话",
                    },
                },
                "required": ["name", "desc"],
            },
        },
        "props": {
            "type": "array",
            "description": "关键道具。画布会为每件铺一张道具特写图。只收推动剧情的物件，别把背景摆件都列上。",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "道具名"},
                    "desc": {"type": "string", "description": "材质、尺寸、磨损、颜色等可出图的细节"},
                    "scene_no": {"type": "integer", "description": "首次出现在第几场"},
                },
                "required": ["name", "desc"],
            },
        },
        "scenes": {
            "type": "array",
            "description": "场列表",
            "items": {
                "type": "object",
                "properties": {
                    "scene_no": {"type": "integer", "description": "场号，从 1 开始"},
                    "location": {"type": "string", "description": "地点，如「堂屋」"},
                    "time_of_day": {"type": "string", "description": "时间，如「夜」"},
                    "int_ext": {"type": "string", "enum": ["内景", "外景"]},
                    "dramatic_goal": {"type": "string", "description": "本场戏剧目标"},
                    "power_geometry": {"type": "string", "description": "权力几何：谁高谁低、谁进谁退"},
                    "characters": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "出场角色名",
                    },
                    "beats": {
                        "type": "array",
                        "description": "节拍（镜头认领单位）",
                        "items": {
                            "type": "object",
                            "properties": {
                                "beat_no": {"type": "integer", "description": "节拍号，从 1 开始"},
                                "kind": {
                                    "type": "string",
                                    "enum": ["action", "dialogue", "emotion"],
                                    "description": "动作 / 台词 / 情绪",
                                },
                                "characters": {"type": "array", "items": {"type": "string"}},
                                "dialogue": {"type": "string", "description": "台词原文，无台词留空"},
                                "action": {"type": "string", "description": "动作与画面描述"},
                                "tone": {"type": "string", "description": "表演基调"},
                                "est_seconds": {"type": "number", "description": "预估秒数"},
                            },
                            "required": ["beat_no", "kind"],
                        },
                    },
                },
                "required": ["scene_no", "beats"],
            },
        },
    },
    "required": ["episode_no", "title", "scenes"],
}

_SEGMENT_SCHEMA = {
    "type": "object",
    "description": "一个视频段（对应画布上一个视频节点）",
    "properties": {
        "scene_id": {"type": "string", "description": "所属场 ID，从 get_episode 取"},
        "segment_no": {"type": "integer", "description": "段号，场内从 1 开始"},
        "beat_start": {"type": "integer", "description": "认领的起始节拍号"},
        "beat_end": {"type": "integer", "description": "认领的结束节拍号（含）"},
        "target_duration_s": {"type": "number", "description": "段目标时长，应等于镜时长之和"},
        "model": {"type": "string", "description": "视频模型，默认继承项目锁"},
        "shots": {
            "type": "array",
            "description": "镜头列表（段内展开，不单独占画布节点）",
            "items": {
                "type": "object",
                "properties": {
                    "shot_no": {"type": "integer"},
                    "beat_start": {"type": "integer"},
                    "beat_end": {"type": "integer"},
                    "duration_s": {"type": "number", "description": "镜时长秒"},
                    "shot_size": {
                        "type": "string",
                        "description": "景别。取值见 get_camera_enums",
                    },
                    "camera_view": {
                        "type": "string",
                        "description": "视角角度。取值见 get_camera_enums",
                    },
                    "camera_move": {
                        "type": "string",
                        "description": "运镜。取值见 get_camera_enums",
                    },
                    "anchor_character": {"type": "string", "description": "主锚点角色"},
                    "narrative_function": {"type": "string", "description": "本镜叙事职责"},
                    "expression": {"type": "string", "description": "具体可见表情与呼吸"},
                    "emphasis": {"type": "string", "description": "台词重音；无台词留空"},
                    "state_before": {"type": "string", "description": "镜头动作前状态"},
                    "state_after": {"type": "string", "description": "镜头动作后状态"},
                    "action": {"type": "string", "description": "画面动作"},
                    "dialogue": {"type": "string", "description": "本镜台词"},
                    "tone": {"type": "string", "description": "表演基调"},
                    "sound": {"type": "string", "description": "本镜音效"},
                    "light": {"type": "string", "description": "光影"},
                },
                "required": ["shot_no", "duration_s", "shot_size", "camera_view", "camera_move"],
            },
        },
    },
    "required": ["scene_id", "segment_no", "target_duration_s", "shots"],
}

_CANVAS_OPS_SCHEMA = {
    "type": "array",
    "description": (
        "按顺序执行的运维列表。一条链就写一批：add_node × N + connect × (N-1)。"
        "节点 id 不传会自动生成，同批 connect 里要用你写的 id。"
    ),
    "items": {
        "type": "object",
        "properties": {
            "op": {
                "type": "string",
                "enum": ["add_node", "update_node", "delete_node", "connect", "disconnect"],
            },
            "id": {
                "type": "string",
                "description": "节点 id。add_node 可自取（如 script1），update/delete 必须是已有 id",
            },
            "kind": {
                "type": "string",
                "enum": ["text", "image", "video", "compose", "agent"],
                "description": "add_node 必填。素材节点只能用已有 asset_id，不在此列",
            },
            "data": {
                "type": "object",
                "description": (
                    "节点参数。text: {title, content}；"
                    "image: {prompt, model(默认 gpt-image-2.5), aspect_ratio}；"
                    "video: {prompt, model(MiniMax-H3), resolution(480P/768P/1080P/2K/4K), "
                    "ratio(9:16/16:9/21:9/1:1/3:4/4:3), duration(4~15秒整数), segment_id}"
                ),
            },
            "after": {
                "type": "string",
                "description": "add_node 不传坐标时排在这个节点右侧；链式搭建填上一个节点 id",
            },
            "x": {"type": "number", "description": "不传就自动排布，一般不用传"},
            "y": {"type": "number"},
            "source": {"type": "string", "description": "connect / disconnect 的起点节点 id"},
            "target": {"type": "string", "description": "connect / disconnect 的终点节点 id"},
            "source_type": {
                "type": "string",
                "description": "不传会按起点节点推断（text→STRING、image→IMAGE）",
            },
            "edge_id": {"type": "string", "description": "disconnect 用 id 指定，也可用 source+target"},
        },
        "required": ["op"],
    },
}


def tool_specs() -> list[dict[str, Any]]:
    return [
        _tool(
            "get_project",
            "读项目概况：选题、故事总纲、七道锁、目标时长、状态。开工前先看这个。",
            {},
            [],
        ),
        _tool(
            "update_story_summary",
            "写入或修改项目级故事总纲。用户要求补全整体故事、修改全剧主线/阶段推进/结局时必须调这个工具落库，"
            "不能只在聊天里回复。总纲应包含完整因果、主角目标、核心冲突、四阶段推进和人物关系。",
            {
                "project_id": {"type": "string"},
                "story_summary": {
                    "type": "string",
                    "description": "完整故事总纲，建议 500~1200 字，可使用【全剧故事】等小标题",
                },
            },
            ["project_id", "story_summary"],
        ),
        _tool(
            "get_camera_enums",
            "读机位的合法取值（景别/视角/运镜）与四条硬规则。写分镜前必调，别凭印象填。",
            {},
            [],
        ),
        _tool("list_episodes", "列出分集（集号、标题、时长）。", {}, []),
        _tool(
            "get_episode",
            "取整集结构：场 + 节拍（含场 ID 与节拍号）。写分镜前用它拿 scene_id 与 beat_no。",
            {"episode_id": {"type": "string"}},
            ["episode_id"],
        ),
        _tool(
            "upsert_episode",
            "整集写入（集 + 场 + 节拍）。按集号/场号/节拍号幂等覆盖，多余的会删除。"
            "一次写一整集，不要一个节拍一次调用。",
            {"project_id": {"type": "string"}, "episode": _EPISODE_SCHEMA},
            ["project_id", "episode"],
        ),
        _tool(
            "save_script",
            "把剧本正文文本直接落库：自动按「第N集」切集、按「场N」切场、识别台词与动作，"
            "解析成结构化场/节拍/人物/道具后写进项目。**写剧本优先用这个**——"
            "只传正文文本，不要自己拼结构化 JSON（自己拼容易漏字段、且输出量过大会超时）。",
            {
                "project_id": {"type": "string"},
                "text": {
                    "type": "string",
                    "description": (
                        "剧本正文。分集用「第N集 标题」，分场用「场N 日/夜 内/外 地点」，"
                        "台词用「角色：台词」，动作用普通段落。"
                    ),
                },
                "target_duration_s": {
                    "type": "integer",
                    "description": "每集目标时长（秒），不传用项目设定",
                },
            },
            ["project_id", "text"],
        ),
        _tool(
            "write_outline",
            "写/改分集大纲（只有集标题 + 一句话钩子，没有正文）。"
            "**用户说「重新生成大纲」「改大纲」「调整分集走向」时必须调这个工具落库**——"
            "只在聊天里列出大纲不算完成：剧本页读的是库里的数据，不落库用户那边看不到任何变化。"
            "已有正文的集只会更新标题和钩子，场和节拍不会被删。",
            {
                "project_id": {"type": "string"},
                "episodes": {
                    "type": "array",
                    "description": "要写入的集，一次给全。没列到的集保持原样。",
                    "items": {
                        "type": "object",
                        "properties": {
                            "episode_no": {"type": "integer", "description": "集号，从 1 开始"},
                            "title": {
                                "type": "string",
                                "description": "集标题，不要带「第N集」前缀",
                            },
                            "hook": {
                                "type": "string",
                                "description": "一句话钩子，20~35 字，必须留悬念",
                            },
                        },
                        "required": ["episode_no", "title", "hook"],
                    },
                },
            },
            ["project_id", "episodes"],
        ),
        _tool(
            "clear_outline",
            "删除全部分集大纲（只删 status=outline 的空壳集，有正文的集不动）。"
            "用户说「删掉所有大纲」「清空大纲」「大纲全不要了」时调这个 —— "
            "**光在聊天里说「已删除」不算完成，必须调工具落库**。"
            "删完项目就回到没有大纲的状态，要接着出就调 write_outline。",
            {"project_id": {"type": "string"}},
            ["project_id"],
        ),
        _tool(
            "delete_episodes",
            "按集号删除分集（连正文、场、节拍一起删）。给「这几集写废了要整集重来」用。"
            "**这是破坏性操作：用户没说「删正文/删这几集」就不要调**；"
            "只是要换大纲请用 write_outline 或 clear_outline。",
            {
                "project_id": {"type": "string"},
                "episode_nos": {
                    "type": "array",
                    "description": "要删的集号，如 [1,2,3]。范围 1~项目计划集数。",
                    "items": {"type": "integer"},
                },
                "confirm": {
                    "type": "boolean",
                    "description": "必须显式传 true。表示已跟用户确认过要删这些集（含正文）。",
                },
            },
            ["project_id", "episode_nos", "confirm"],
        ),
        _tool(
            "list_segments",
            "列出分镜段与镜头：段号、目标时长、镜头机位、shot_id、哪些镜还没出图。"
            "出图前必须先调这个拿 shot_id。",
            {
                "episode_id": {"type": "string", "description": "按集查（与 scene_id 二选一）"},
                "scene_id": {"type": "string", "description": "按场查"},
            },
            [],
        ),
        _tool(
            "design_storyboard_scene",
            "调用漫剧老李 sd-storyboard-engine 的专业拆镜执行器，为一个场次生成并保存完整文字分镜、"
            "H3 生成段与逐段 CLEAN_GRID 故事板。调用前必须先用 read_skill_file 读取该技能；"
            "工具会执行 15 秒分段、台词原文、节拍覆盖、故事板出口帧和机位规则的硬校验。",
            {
                "scene_id": {
                    "type": "string",
                    "description": "要拆镜的场 ID，从 get_episode 取得",
                },
                "force": {
                    "type": "boolean",
                    "description": "已有分镜时是否在新稿通过门禁后替换旧稿",
                },
            },
            ["scene_id"],
        ),
        _tool(
            "upsert_segment",
            "整段写入（段头 + 全部镜头）。写完立刻返回段级质检结果。",
            {"project_id": {"type": "string"}, "segment": _SEGMENT_SCHEMA},
            ["project_id", "segment"],
        ),
        _tool(
            "set_shot_camera",
            "改单个镜头的机位三项。返回值带该段最新的质检结果，改完能立刻看到是否违规。",
            {
                "shot_id": {"type": "string"},
                "shot_size": {"type": "string"},
                "camera_view": {"type": "string"},
                "camera_move": {"type": "string"},
            },
            ["shot_id"],
        ),
        _tool(
            "get_beat_coverage",
            "节拍覆盖对账：每场哪些节拍没被镜头认领、哪些被重复认领。切完分镜要跑一次。",
            {"episode_id": {"type": "string"}},
            ["episode_id"],
        ),
        _tool(
            "compile_seven_seg",
            "把段编译成七段式投喂稿。返回正文、字数、分栏预算与门禁问题。",
            {"segment_id": {"type": "string"}},
            ["segment_id"],
        ),
        _tool(
            "run_qc",
            "机位质检（M1~M8）：景别/机位/运镜/时长/字数门禁。改完镜头跑一次。",
            {"segment_id": {"type": "string"}},
            ["segment_id"],
        ),
        _tool(
            "list_canvases",
            "列出本项目的画布（id / 名称 / 节点数 / 版本）。多画布时先看再决定改哪张。",
            {},
            [],
        ),
        _tool(
            "get_canvas",
            "读当前画布：节点（id/种类/摘要/坐标）、连线、版本号。改画布前先调它拿 id。",
            {
                "canvas_id": {
                    "type": "string",
                    "description": "不传就用当前画布（用户正在看的那张）",
                }
            },
            [],
        ),
        _tool(
            "ensure_canvas",
            "确保项目里有一张画布：有就返回第一张，没有就建一张空的。要另起一张时传 name。",
            {
                "name": {"type": "string", "description": "新画布名，如「第 2 集 · 支线」"},
                "force_new": {"type": "boolean", "description": "true 时总是新建一张"},
            },
            [],
        ),
        _tool(
            "apply_canvas_ops",
            "在画布上批量增删改连。用户说「搭个工作流 / 铺一条链 / 加个节点 / 改参数」时用它，"
            "不要只在对话里描述流程。一条链一次提交：先 add_node（不传坐标会自动排到右侧），"
            "再 connect。返回新的 revision 与节点 id。",
            {
                "canvas_id": {"type": "string", "description": "不传就改当前画布"},
                "ops": _CANVAS_OPS_SCHEMA,
                "base_revision": {
                    "type": "integer",
                    "description": "可选。传了就会校验版本，冲突时返回最新 revision",
                },
                "note": {"type": "string", "description": "版本备注，写进历史，如「智能体铺三段链」"},
            },
            ["ops"],
        ),
        _tool(
            "produce_episode",
            "一条龙：写剧本 + 切分镜 + 铺画布，一次调用完成一整集。"
            "用户说「把这一集写出来并铺成画布 / 从剧本生成分镜和节点」时用它，别拆成三次调用。"
            "硬要求：① 项目七道锁已锁完；② 每个节拍必须被恰好一个镜头认领 —— "
            "镜头数要与节拍数一一对应，一镜跨多拍或两镜抢一拍都会进 conflicts；"
            "③ 机位三要素取 get_camera_enums 的枚举。返回 ready=true 才算能进生成。",
            {
                "project_id": {"type": "string"},
                "episode": _EPISODE_SCHEMA,
                "segments": {
                    "type": "array",
                    "description": (
                        "分镜段。每项至少给场景（scene_no 场号，比 scene_id 好记）、"
                        "segment_no、beat_start/beat_end、target_duration_s 和 shots"
                    ),
                    # 这里放开 scene_id 必填：调用方给场号就够了，解析在 service 里做
                    "items": {
                        **_SEGMENT_SCHEMA,
                        "required": ["segment_no", "target_duration_s", "shots"],
                    },
                },
                "make_canvas": {
                    "type": "boolean",
                    "description": "是否顺手铺成画布节点，默认 true",
                },
            },
            ["episode"],
        ),
        _tool(
            "build_subject_prompt",
            "给角色 / 场景 / 道具生成设定图提示词（按项目绑定的 sd-asset-engine 技能模板展开："
            "角色四格资产板 + 身份外观三件套 + 反漂移清单，场景九宫格机位，道具四格多角度）。"
            "**出设定图前必须先调这个**，再把它返回的 prompt 和 target_id 原样传给 run_image —— "
            "自己手写提示词会丢掉版式与禁止项，出图必然漂移。一次调用约 30~90 秒，同一个人第二次会秒回。",
            {
                "project_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["character", "scene", "prop"]},
                "name": {"type": "string", "description": "角色名 / 场景地点名 / 道具名"},
                "desc": {
                    "type": "string",
                    "description": "已知描述，从人物小传、场头或道具清单里抄，没有就留空",
                },
                "aspect_ratio": {"type": "string", "description": "默认按类型：角色/场景 16:9，道具 1:1"},
            },
            ["project_id", "kind", "name"],
        ),
        _tool(
            "run_image",
            "生成一张图并等到完成（最多 90 秒）。出分镜图传 target_kind='shot' + target_id=shot_id，"
            "会自动回写镜头并让锚点从「待接」升「已接」。扣当前用户的积分。",
            {
                "project_id": {"type": "string"},
                "prompt": {
                    "type": "string",
                    "description": "画面提示词：景别+主体+动作+光线+风格。不写台词与剧情。",
                },
                "model": {"type": "string", "description": "默认 gpt-image-2"},
                "aspect_ratio": {"type": "string", "description": "默认 9:16"},
                "target_kind": {
                    "type": "string",
                    "enum": ["shot", "storyboard", "project", "subject"],
                    "description": "故事板图用 storyboard 并把 target_id 设为生成段 ID；设定图用 subject",
                },
                "target_id": {"type": "string"},
                "reference_asset_ids": {"type": "array", "items": {"type": "string"}},
                "force": {"type": "boolean", "description": "true 绕开 60 秒幂等窗口强制重出"},
            },
            ["project_id", "prompt"],
        ),
        _tool(
            "run_video",
            "提交视频生成，立刻返回 task_id（视频要 1~5 分钟，别等）。"
            "首尾帧与参考图不能混用：承接用 first_frame_asset_id，锁角色用 reference_asset_ids。",
            {
                "project_id": {"type": "string"},
                "prompt": {"type": "string", "description": "视频提示词，350~500 词写满一段"},
                "segment_id": {"type": "string", "description": "绑定分镜段，完成后回写成片"},
                "resolution": {"type": "string", "description": "480P/768P/1080P/2K/4K"},
                "duration": {"type": "integer", "description": "H3 单段时长：4–15 秒整数"},
                "ratio": {"type": "string", "description": "默认 9:16"},
                "first_frame_asset_id": {"type": "string"},
                "last_frame_asset_id": {"type": "string"},
                "reference_asset_ids": {"type": "array", "items": {"type": "string"}},
                "force": {"type": "boolean"},
            },
            ["project_id", "prompt"],
        ),
        _tool(
            "get_task",
            "查生成任务状态。成功时返回可直接展示的图片/视频地址。",
            {"task_id": {"type": "string"}},
            ["task_id"],
        ),
        _tool(
            "list_skills",
            "列出本项目已绑定的技能（名字、版本、用途摘要）。先看有什么，再决定翻哪一份。",
            {},
            [],
        ),
        _tool(
            "read_skill_file",
            "读技能内容。两种用法：① section='章节标题' 只读 SKILL.md 某一章（推荐，省上下文）；"
            "② path='references/xxx.md' 读具体参考文件。不传则读 SKILL.md 开头部分。",
            {
                "skill": {"type": "string", "description": "技能名"},
                "section": {"type": "string", "description": "章节标题，可只写关键词"},
                "path": {"type": "string", "description": "技能内文件相对路径"},
            },
            ["skill"],
        ),
        _tool(
            "search_skill",
            "在技能正文与全部参考文件里搜关键词，返回命中行和所属章节。"
            "比通读省上下文——想找某条规则但不确定在哪时用它。",
            {
                "skill": {"type": "string"},
                "keyword": {"type": "string", "description": "中文关键词，如「90 度」「段缝」"},
            },
            ["skill", "keyword"],
        ),
    ]


class AgentToolbox:
    """工具执行器。所有写操作都校验项目归属，没有旁路。"""

    def __init__(
        self,
        session: AsyncSession,
        user: AppUser,
        project_id: str,
        bundles: list[SkillBundle],
        canvas_id: str | None = None,
        image_model: str | None = None,
        video_model: str | None = None,
    ) -> None:
        self.session = session
        self.user = user
        self.project_id = project_id
        self.bundles = bundles
        self._by_name = {b.name: b for b in bundles}
        # 用户当前正在看的那张画布；空则按「项目第一张」解析
        self.canvas_id = (canvas_id or "").strip() or None
        # 用户在界面上选定的出图 / 视频模型。优先级高于模型自己填的 ——
        # 用户既然主动挑了，就该由用户说了算，不能让 LLM 悄悄换成别的。
        self.image_model = (image_model or "").strip() or None
        self.video_model = (video_model or "").strip() or None
        # 本轮是否动过画布 —— 前端据此判断要不要静默重载
        self.canvas_changed = False
        # 本轮是否动过剧本（集/场/拍/大纲）—— 剧本页据此自动刷新
        self.script_changed = False
        # 本轮是否写入分镜 —— 智能体面板可通知导演台刷新
        self.storyboard_changed = False
        # 专业拆镜工具内部已经有“初稿 + 一次修正”。Agent 层禁止再次整场重跑，
        # 否则低质量模型会在同一请求里循环几十轮。
        self.storyboard_design_called = False
        self.storyboard_design_error: dict[str, Any] | None = None
        # 记下本轮读了哪些技能文件，前端可以展示"它看了什么"
        self.loaded_files: list[str] = []

    # ---------------- 分发 ----------------

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            return {"ok": False, "error": {"code": "unknown_tool", "message": f"没有这个工具：{name}"}}
        try:
            result = await handler(**self._clean(name, args))
            return {"ok": True, **result} if isinstance(result, dict) else {"ok": True, "data": result}
        except AppError as exc:
            detail = (
                exc.detail
                if isinstance(exc.detail, dict)
                else {"detail": exc.detail}
                if exc.detail is not None
                else {}
            )
            return {
                "ok": False,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    **detail,
                    **({"hint": exc.hint} if exc.hint else {}),
                },
            }
        except TypeError as exc:
            return {
                "ok": False,
                "error": {
                    "code": "bad_arguments",
                    "message": f"参数不对：{exc}",
                    "hint": "对照工具描述里的参数名重新填",
                },
            }
        except Exception as exc:  # noqa: BLE001
            log.exception("工具 %s 执行异常", name)
            return {"ok": False, "error": {"code": "tool_error", "message": str(exc)}}

    def _clean(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """丢掉模型多给的参数。

        模型很爱自作主张塞 `project_id`（schema 里为了让它有上下文概念所以写了），
        而实现一律从 `self.project_id` 取 —— 不清理会 TypeError。
        """
        if not isinstance(args, dict):
            return {}
        args = dict(args)
        args.pop("project_id", None)
        args.pop("skill_name", None)
        return args

    # ---------------- 项目与枚举 ----------------

    async def _t_get_project(self) -> dict[str, Any]:
        project = await project_service.get_project(self.session, self.user.id, self.project_id)
        locks = project.locks_json or {}
        return {
            "project": {
                "id": project.id,
                "name": project.name,
                "description": project.description,
                "story_summary": project.story_summary,
                "status": project.status,
                "target_duration_s": project.target_duration_s,
                "locks": locks,
                "lock_version": project.lock_version,
            },
            "next_step": (
                "锁已冻结，可以写剧本与分镜"
                if project.status == "locked"
                else "七道锁未锁完，先到项目页把锁配齐，否则写剧本会被拒"
            ),
        }

    async def _t_update_story_summary(self, story_summary: str) -> dict[str, Any]:
        summary = story_summary.strip()
        if len(summary) < 80:
            raise AppError(
                "故事总纲太短，至少要讲清主角目标、核心冲突、阶段推进和结局方向",
                code="story_summary_too_short",
            )
        if len(summary) > 12000:
            raise AppError("故事总纲超过 12000 字，请压缩后再保存", code="story_summary_too_long")
        project = await project_service.update_project(
            self.session,
            self.user.id,
            self.project_id,
            story_summary=summary,
        )
        self.script_changed = True
        return {
            "project_id": project.id,
            "story_summary": project.story_summary,
            "chars": len(project.story_summary),
            "next_step": "故事总纲已写入项目，可继续按它修改分集大纲或生成正文",
        }

    async def _t_get_camera_enums(self) -> dict[str, Any]:
        return camera_rules.enum_payload()

    # ---------------- 画布 ----------------

    async def _resolve_canvas(self, canvas_id: str | None = None, *, create: bool = False):
        """定位画布：显式 id → 当前画布 → 项目第一张 → （可选）新建一张。"""
        from app.domain.services import canvas_service

        cid = (canvas_id or "").strip() or self.canvas_id
        if cid:
            canvas = await canvas_service.get_owned(self.session, self.user, cid)
            self.canvas_id = canvas.id
            return canvas
        rows = await canvas_service.list_canvases(self.session, self.user, self.project_id)
        if rows:
            self.canvas_id = rows[0].id
            return rows[0]
        if not create:
            raise AppError(
                "这个项目还没有画布",
                code="canvas_not_found",
                hint="用 ensure_canvas 建一张（force_new 可另起），再 apply_canvas_ops",
            )
        canvas = await canvas_service.create_canvas(
            self.session, self.user, self.project_id, name="画布 1", origin="agent", note="agent init"
        )
        self.canvas_id = canvas.id
        return canvas

    async def _t_list_canvases(self) -> dict[str, Any]:
        from app.domain.services import canvas_service

        rows = await canvas_service.list_canvases(self.session, self.user, self.project_id)
        return {
            "total": len(rows),
            "current": self.canvas_id,
            "items": [
                {
                    "id": c.id,
                    "name": c.name,
                    "node_count": c.node_count,
                    "edge_count": c.edge_count,
                    "revision": c.head_revision,
                }
                for c in rows
            ],
        }

    async def _t_get_canvas(self, canvas_id: str | None = None) -> dict[str, Any]:
        from app.domain.services import canvas_service

        canvas = await self._resolve_canvas(canvas_id)
        return canvas_service.canvas_brief(canvas)

    async def _t_ensure_canvas(
        self, name: str | None = None, force_new: bool = False
    ) -> dict[str, Any]:
        from app.domain.services import canvas_service

        if not force_new:
            canvas = await self._resolve_canvas(create=True)
            return {"created": False, **canvas_service.canvas_brief(canvas)}
        canvas = await canvas_service.create_canvas(
            self.session,
            self.user,
            self.project_id,
            name=(name or "新画布")[:128],
            origin="agent",
            note="agent new canvas",
        )
        self.canvas_id = canvas.id
        return {"created": True, **canvas_service.canvas_brief(canvas)}

    async def _t_apply_canvas_ops(
        self,
        ops: list[dict[str, Any]],
        canvas_id: str | None = None,
        base_revision: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        from app.domain.services import canvas_service

        canvas = await self._resolve_canvas(canvas_id, create=True)
        canvas, report = await canvas_service.apply_ops(
            self.session,
            self.user,
            canvas.id,
            ops,
            base_revision=base_revision,
            note=(note or "agent")[:160],
        )
        self.canvas_changed = True
        return report

    async def _t_produce_episode(
        self,
        episode: dict[str, Any],
        segments: list[dict[str, Any]] | None = None,
        make_canvas: bool = True,
    ) -> dict[str, Any]:
        """一条龙落一整集。与 MCP 的 produce_episode 共用同一个 service。

        故意做成一层薄封装：编排逻辑（场景号解析、逐段质检、铺画布）都在
        production_service 里，两个驱动端改一处就同步生效。
        """
        from app.domain.services import production_service

        data = await production_service.produce_episode(
            self.session,
            self.user,
            self.project_id,
            episode=episode,
            segments=segments or [],
            make_canvas=make_canvas,
        )
        if data.get("canvas"):
            self.canvas_changed = True
        return data

    # ---------------- 剧本 ----------------

    async def _t_list_episodes(self) -> dict[str, Any]:
        rows = await script_service.list_episodes(self.session, self.project_id)
        return {
            "total": len(rows),
            "items": [
                {
                    "id": e.id,
                    "episode_no": e.episode_no,
                    "title": e.title,
                    "target_duration_s": e.target_duration_s,
                    "status": e.status,
                }
                for e in rows
            ],
        }

    async def _t_get_episode(self, episode_id: str) -> dict[str, Any]:
        ep = await script_service.get_episode_detail(self.session, self.project_id, episode_id)
        data = episode_out(ep)
        # 场与节拍是必需的，但正文不必回给模型（它自己有）
        for sc in data.get("scenes", []):
            sc.pop("status", None)
        return {"episode": data}

    async def _t_upsert_episode(self, episode: dict[str, Any]) -> dict[str, Any]:
        ep = await script_service.upsert_episode(self.session, self.user.id, self.project_id, episode)
        self.script_changed = True
        data = episode_out(ep)
        project = await project_service.get_project(self.session, self.user.id, self.project_id)
        dur = project.target_duration_s or 0
        from app.domain.services.script_writer_service import quality_report_from_metrics

        est = int(data["est_seconds"] or 0)
        quality = quality_report_from_metrics(
            est_seconds=est,
            target_duration_s=dur,
            scene_count=len(data.get("scenes") or []),
            beat_count=int(data.get("beat_total") or 0),
            dialogue_chars=sum(
                len(str(b.get("dialogue") or ""))
                for sc in (data.get("scenes") or [])
                for b in (sc.get("beats") or [])
                if b.get("kind") == "dialogue"
            ),
        )
        if ep.status != "locked":
            ep.status = "draft" if quality["ok"] else "needs_revision"
            await self.session.commit()
        warn = [str(x["message"]) for x in quality["issues"]]
        return {
            "episode": {
                "id": data["id"],
                "episode_no": data["episode_no"],
                "title": data["title"],
                "scenes": len(data["scenes"]),
                "beats": data["beat_total"],
                "est_seconds": est,
            },
            "warnings": warn,
            "quality": quality,
            "scene_ids": [{"scene_no": s["scene_no"], "id": s["id"]} for s in data["scenes"]],
            "next_step": (
                "正文已通过，可用 scene_ids 生成分镜"
                if quality["ok"]
                else "正文已保留为待完善稿；先修复 quality.issues，再次整集写入，通过后才能生成正式分镜"
            ),
        }

    async def _t_save_script(
        self, text: str, target_duration_s: int | None = None
    ) -> dict[str, Any]:
        """把剧本文本解析成结构并落库。模型只管写文本，解析交给平台。

        落库走 `script_writer_service.persist_episode` —— 与剧本页
        「重写全部正文」同一条路径，解析口径只有一份。
        """
        from app.domain import script_parser
        from app.domain.services import script_writer_service

        text = (text or "").strip()
        if len(text) < 10:
            return {"saved": 0, "note": "文本太短，至少写 10 个字"}

        project = await project_service.get_project(self.session, self.user.id, self.project_id)
        dur = int(target_duration_s or project.target_duration_s or 0)

        # 一次可能写了好几集，逐集落库
        items: list[dict[str, Any]] = []
        drafts = script_parser.parse_script_full(text).episodes
        for idx, draft in enumerate(drafts):
            res = await script_writer_service.persist_episode(
                self.session,
                owner_id=self.user.id,
                project_id=self.project_id,
                text=text,
                episode_no=draft.episode_no,
                target_duration_s=dur,
                title=draft.title,
                logline=draft.logline,
                episode_index=idx,
            )
            if not res["ok"]:
                items.append(
                    {"ok": False, "episode_no": draft.episode_no, "error": res["error"][:200]}
                )
                continue
            ep = res["episode"]
            # est_seconds 要从库里读回：只量这一集，不能把多集混在一起算
            data = episode_out(
                await script_service.get_episode_detail(
                    self.session, self.project_id, ep["id"]
                )
            )
            items.append(
                {
                    "ok": True,
                    "episode_no": data["episode_no"],
                    "title": data["title"],
                    "scenes": len(data["scenes"]),
                    "beats": data["beat_total"],
                    "est_seconds": data["est_seconds"],
                    "episode_id": data["id"],
                    "status": data["status"],
                    "quality": data.get("quality"),
                }
            )

        self.script_changed = True
        needs_revision = [
            f"第{i['episode_no']}集 {i['est_seconds']} 秒"
            for i in items
            if i.get("ok") and i.get("status") == "needs_revision"
        ]
        return {
            "saved": sum(1 for i in items if i["ok"]),
            "total": len(items),
            "items": items,
            "warnings": (
                [f"以下正文已保留为待完善稿，尚未通过约 {dur} 秒验收：" + "、".join(needs_revision)]
                if needs_revision else []
            ),
            "next_step": (
                "先完善未通过的集；全部通过后再生成分镜"
                if needs_revision
                else "正文已通过，可进入分镜阶段"
            ),
        }

    async def _t_write_outline(self, episodes: list[dict[str, Any]]) -> dict[str, Any]:
        """只写大纲：集标题 + 一句话钩子。有正文的集不碰场和节拍。

        为什么必须单独一个工具：剧本页的大纲读的是 script_episode 里 status='outline' 的行。
        智能体只在聊天里把大纲列一遍、不落库的话，用户切到剧本页看到的还是旧大纲，
        两边就"不同步"了 —— 每个字都对不上。
        """
        if not isinstance(episodes, list) or not episodes:
            return {"saved": 0, "note": "episodes 不能为空"}

        rows = await script_service.list_episodes(self.session, self.project_id)
        existing = {e.episode_no: e for e in rows}
        project = await project_service.get_project(self.session, self.user.id, self.project_id)
        max_no = project.episode_count or 0

        created: list[int] = []
        updated: list[int] = []
        title_only: list[int] = []
        skipped: list[dict[str, Any]] = []

        for item in episodes:
            if not isinstance(item, dict):
                skipped.append({"reason": "这一项不是对象"})
                continue
            try:
                no = int(item.get("episode_no") or 0)
            except (TypeError, ValueError):
                skipped.append(
                    {"episode_no": item.get("episode_no"), "reason": "集号不是数字"}
                )
                continue
            title = str(item.get("title") or "").strip()[:128]
            hook = str(item.get("hook") or item.get("logline") or "").strip()
            if no <= 0 or not title:
                skipped.append({"episode_no": no, "reason": "缺集号或标题"})
                continue
            if max_no and no > max_no:
                skipped.append(
                    {"episode_no": no, "reason": f"超过项目计划集数 {max_no}，不建"}
                )
                continue

            ep = existing.get(no)
            has_body = ep is not None and ep.status != "outline"
            payload: dict[str, Any] = {"episode_no": no, "title": title, "logline": hook}
            # 已有正文的集不能把 status 退回 outline —— 剧本页会把它当成「还没写正文」
            if not has_body:
                payload["status"] = "outline"
            await script_service.upsert_episode(
                self.session, self.user.id, self.project_id, payload
            )
            if ep is None:
                created.append(no)
            elif has_body:
                title_only.append(no)
            else:
                updated.append(no)

        self.script_changed = True
        return {
            "created": created,
            "updated": updated,
            "title_only_on_written": title_only,
            "skipped": skipped,
            "total_saved": len(created) + len(updated) + len(title_only),
            "note": "大纲已落库，剧本页会自动刷新。有正文的集只改了标题和钩子，场/拍没动。",
        }

    async def _t_clear_outline(self) -> dict[str, Any]:
        """删掉全部只有大纲的集。有正文的集留着。

        模型以前会回「平台没有删除接口」——确实没有，所以补了这个。
        不落库的"已删除"是假的：剧本页读库，旧大纲还在那儿。
        """
        rows = await script_service.list_episodes(self.session, self.project_id)
        written = [e.episode_no for e in rows if e.status != "outline"]
        removed = await script_service.clear_outline(self.session, self.project_id)
        self.script_changed = True
        return {
            "removed": removed,
            "kept_written": written,
            "note": (
                f"删了 {removed} 集大纲。"
                + (f"第 {written[0]}~{written[-1]} 集有正文，保留没动。" if written else "")
                + "剧本页会自动刷新。要重出一版就调 write_outline。"
            ),
        }

    async def _t_delete_episodes(
        self, episode_nos: list[int], confirm: bool = False
    ) -> dict[str, Any]:
        """按集号整集删除（含正文）。破坏性操作，必须 confirm=True。"""
        if not confirm:
            return {
                "deleted": [],
                "note": "没删。删整集会连正文一起删，先把要删的集号和「会丢正文」告诉用户，"
                "用户明确同意后再带 confirm=true 调一次。",
            }
        if not isinstance(episode_nos, list) or not episode_nos:
            return {"deleted": [], "note": "episode_nos 不能为空"}

        deleted: list[dict[str, Any]] = []
        missing: list[int] = []
        for raw in episode_nos[:40]:
            try:
                no = int(raw)
            except (TypeError, ValueError):
                continue
            title = await script_service.delete_episode_by_no(self.session, self.project_id, no)
            if title is None:
                missing.append(no)
            else:
                deleted.append({"episode_no": no, "title": title})

        self.script_changed = True
        return {
            "deleted": deleted,
            "not_found": missing,
            "note": f"删了 {len(deleted)} 集。要重新写就调 write_outline 或 save_script。",
        }

    # ---------------- 分镜 ----------------

    async def _t_list_segments(
        self, episode_id: str | None = None, scene_id: str | None = None
    ) -> dict[str, Any]:
        if not episode_id and not scene_id:
            episodes = await script_service.list_episodes(self.session, self.project_id)
            if not episodes:
                return {"total_segments": 0, "items": [], "hint": "还没有分集，先 upsert_episode"}
            episode_id = episodes[0].id
        rows = (
            await storyboard_service.list_segments_by_episode(self.session, episode_id)
            if episode_id
            else await storyboard_service.list_segments(self.session, scene_id or "")
        )
        items = []
        pending = []
        for s in rows:
            data = segment_out(s)
            shots = [
                {
                    "id": sh["id"],
                    "shot_no": sh["shot_no"],
                    "duration_s": sh["duration_s"],
                    "camera": f"{sh['shot_size']}·{sh['camera_view']}·{sh['camera_move']}",
                    "has_image": bool(sh["keyframe_asset_id"]),
                }
                for sh in data["shots"]
            ]
            for sh in shots:
                if not sh["has_image"]:
                    pending.append({"shot_id": sh["id"], "segment_no": s.segment_no})
            items.append(
                {
                    "id": s.id,
                    "segment_no": s.segment_no,
                    "target_duration_s": s.target_duration_s,
                    "beats": [s.beat_start, s.beat_end],
                    "qc_status": s.qc_status,
                    "render_asset_id": s.render_asset_id,
                    "shots": shots,
                }
            )
        return {
            "total_segments": len(items),
            "total_shots": sum(len(x["shots"]) for x in items),
            "shots_without_image": len(pending),
            "pending_shots": pending[:20],
            "items": items,
        }

    async def _t_design_storyboard_scene(self, scene_id: str, force: bool = False) -> dict[str, Any]:
        """让 Agent 驱动专业拆镜执行器，而不是在接口里直接调用模型。"""
        if not any(item.startswith("sd-storyboard-engine:") for item in self.loaded_files):
            raise AppError(
                "生成正式分镜前还没有读取 sd-storyboard-engine",
                code="storyboard_skill_not_read",
                hint=(
                    "先调用 read_skill_file(skill='sd-storyboard-engine', section='四、工作流程')，"
                    "并读取 references/storyboard-sheet-template.md，再重试"
                ),
            )
        if self.storyboard_design_called:
            previous = self.storyboard_design_error or {}
            previous_message = str(previous.get("message") or "上一轮没有返回可用分镜")
            raise AppError(
                f"专业拆镜工具已执行，本轮不再重复消耗模型调用。上次结果：{previous_message}",
                code="storyboard_design_retry_exhausted",
                detail=previous,
                hint="运行日志已保留具体失败字段；修正后重新点击本场智能体拆镜",
            )
        self.storyboard_design_called = True
        try:
            result = await storyboard_service.design_storyboard_scene_with_skill(
                self.session,
                self.user.id,
                scene_id,
                force=force,
            )
        except AppError as exc:
            self.storyboard_design_error = exc.to_payload()
            raise
        self.storyboard_changed = bool(result.get("created"))
        rows = await storyboard_service.list_segments(self.session, scene_id)
        coverage = None
        qc: list[dict[str, Any]] = []
        if rows:
            from app.domain.models.script import ScriptScene

            scene = await self.session.get(ScriptScene, scene_id)
            if scene is not None:
                coverage = await storyboard_service.beat_coverage(
                    self.session, scene.episode_id
                )
            for row in rows:
                report = await storyboard_service.qc_segment(self.session, row.id)
                qc.append(
                    {
                        "segment_id": row.id,
                        "segment_no": row.segment_no,
                        "status": report.get("qc_status"),
                        "issues": report.get("issues") or [],
                    }
                )
        current_scene_coverage = next(
            (
                item
                for item in (coverage or {}).get("scenes", [])
                if item.get("scene_id") == scene_id
            ),
            None,
        )
        return {
            **result,
            "coverage_ready": bool(
                current_scene_coverage and current_scene_coverage.get("ready")
            ),
            "coverage": current_scene_coverage,
            "qc": qc,
            "next_step": "确认节拍全覆盖且各段没有 fail 后，可生成故事板图与视频",
        }

    async def _t_upsert_segment(self, segment: dict[str, Any]) -> dict[str, Any]:
        seg = await storyboard_service.upsert_segment(
            self.session, self.user.id, self.project_id, segment
        )
        self.storyboard_changed = True
        issues = camera_rules.validate_shots(seg.shots, float(seg.target_duration_s))
        status = camera_rules.worst_severity(issues)
        seg.qc_status = status
        await self.session.commit()
        return {
            "segment": {
                "id": seg.id,
                "segment_no": seg.segment_no,
                "target_duration_s": float(seg.target_duration_s),
                "shots": len(seg.shots),
            },
            "qc_status": status,
            "issues": [i.to_dict() for i in issues],
            "next_step": "有 fail 就改机位再提交；没有就 compile_seven_seg 看投喂稿",
        }

    async def _t_set_shot_camera(
        self,
        shot_id: str,
        shot_size: str | None = None,
        camera_view: str | None = None,
        camera_move: str | None = None,
    ) -> dict[str, Any]:
        return await storyboard_service.set_shot_camera(
            self.session,
            shot_id,
            shot_size=shot_size,
            camera_view=camera_view,
            camera_move=camera_move,
        )

    async def _t_get_beat_coverage(self, episode_id: str) -> dict[str, Any]:
        return await storyboard_service.beat_coverage(self.session, episode_id)

    async def _t_compile_seven_seg(self, segment_id: str) -> dict[str, Any]:
        return await storyboard_service.compile_segment(self.session, self.user.id, segment_id)

    async def _t_run_qc(self, segment_id: str) -> dict[str, Any]:
        return await storyboard_service.qc_segment(self.session, segment_id)

    # ---------------- 生成 ----------------

    async def _t_build_subject_prompt(
        self,
        kind: str,
        name: str,
        desc: str = "",
        aspect_ratio: str | None = None,
    ) -> dict[str, Any]:
        """按 sd-asset-engine 模板写设定图提示词。和剧本页出图走同一个服务，口径一致。"""
        from app.domain.services import subject_prompt_service

        k = kind if kind in subject_prompt_service._KIND_LABEL else "character"
        ratio = (aspect_ratio or "").strip() or subject_prompt_service.SUBJECT_ASPECT[k]
        prompt, source, reason = await subject_prompt_service.generate(
            self.session,
            kind=k,
            name=name,
            desc=desc,
            ratio=ratio,
            project_id=self.project_id,
        )
        return {
            "kind": k,
            "name": name,
            "prompt": prompt,
            "source": source,
            "fallback_reason": reason,
            "aspect_ratio": ratio,
            "target_id": subject_prompt_service.subject_id(k, name),
            "next_step": (
                "把 prompt 原样传给 run_image（target_kind='subject'、"
                "target_id 用这里的 target_id、aspect_ratio 用这里的），不要改写 prompt"
            ),
        }

    async def _t_run_image(
        self,
        prompt: str,
        model: str | None = None,
        aspect_ratio: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
        reference_asset_ids: list[str] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        # 用户在界面上选的模型优先于模型自己填的
        model = self.image_model or model
        task = await generation_service.submit_image(
            self.session,
            self.user,
            self.project_id,
            prompt=prompt,
            model=model,
            aspect_ratio=aspect_ratio,
            target_kind=target_kind,
            target_id=target_id,
            reference_asset_ids=reference_asset_ids or [],
            created_via="agent",
            force=force,
        )
        task_id = task.id
        # 同步等：图片通常 10~30 秒，等到了直接给地址，Agent 不用来回轮询
        final = await self._wait_task(task_id, IMAGE_WAIT_S)
        balance = await billing_service.balance(self.session, self.user.id)

        if final["status"] != "succeeded":
            return {
                "task_id": task_id,
                "status": final["status"],
                "points_estimated": final["points_estimated"],
                "error": final.get("error"),
                "balance": balance,
                "note": "没在 90 秒内完成。可稍后用 get_task 再查，或减少并发",
            }

        url = thumb = None
        if final.get("asset_id"):
            try:
                asset = await asset_service.get_asset(self.session, final["asset_id"])
                raw, th = asset_service.signed_urls(asset)
                url, thumb = _abs_url(raw), _abs_url(th)
            except AppError:
                pass
        return {
            "task_id": task_id,
            "status": "succeeded",
            "asset_id": final.get("asset_id"),
            "image_url": url,
            "thumb_url": thumb,
            "points_estimated": final["points_estimated"],
            "balance": balance,
            "written_to": f"{target_kind}:{target_id}" if target_kind and target_id else None,
        }

    async def _t_run_video(
        self,
        prompt: str,
        segment_id: str | None = None,
        resolution: str = "480P",
        duration: int = 5,
        ratio: str = "9:16",
        model: str | None = None,
        first_frame_asset_id: str | None = None,
        last_frame_asset_id: str | None = None,
        reference_asset_ids: list[str] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        # 用户在界面上选的模型优先于模型自己填的
        model = self.video_model or model
        task = await generation_service.submit_video(
            self.session,
            self.user,
            self.project_id,
            prompt=prompt,
            model=model,
            resolution=resolution,
            ratio=ratio,
            duration=duration,
            segment_id=segment_id,
            first_frame_asset_id=first_frame_asset_id,
            last_frame_asset_id=last_frame_asset_id,
            reference_asset_ids=reference_asset_ids or [],
            created_via="agent",
            force=force,
        )
        balance = await billing_service.balance(self.session, self.user.id)
        return {
            "task_id": task.id,
            "status": task.status,
            "resolution": resolution,
            "duration": duration,
            "points_estimated": task.points_estimated,
            "balance": balance,
            "note": "视频要 1~5 分钟。先告诉用户已提交，需要结果时用 get_task 查",
        }

    async def _t_get_task(self, task_id: str) -> dict[str, Any]:
        task = await generation_service.get_owned_task(self.session, self.user, task_id)
        raw = thumb = None
        if task.asset_id:
            try:
                asset = await asset_service.get_asset(self.session, task.asset_id)
                r, t = asset_service.signed_urls(asset)
                raw, thumb = _abs_url(r), _abs_url(t)
            except AppError:
                pass
        return {"task": generation_service.task_out(task, asset_url=raw, thumb_url=thumb)}

    async def _wait_task(self, task_id: str, timeout_s: int) -> dict[str, Any]:
        """轮询到终态。用独立 session —— 主 session 里的对象是快照，看不到 runner 的写入。"""
        deadline = asyncio.get_event_loop().time() + timeout_s
        last: dict[str, Any] = {}
        while True:
            async with session_scope() as s:
                task = await generation_service.get_task(s, task_id)
                last = generation_service.task_out(task)
            if last["status"] in ("succeeded", "failed", "cancelled"):
                return last
            if asyncio.get_event_loop().time() >= deadline:
                return last
            await asyncio.sleep(POLL_INTERVAL_S)

    # ---------------- 技能 ----------------

    async def _t_list_skills(self) -> dict[str, Any]:
        bindings = await skill_service.list_bindings(self.session, self.project_id)
        return {
            "total": len(bindings),
            "items": [
                {
                    "name": b["name"],
                    "version": b["version"],
                    "display_name": b["display_name"],
                    "summary": b["description"][:200],
                    "references": (b["stats"] or {}).get("references", 0),
                    "scripts": (b["stats"] or {}).get("scripts", 0),
                }
                for b in bindings
            ],
            "note": "技能地图已在系统提示里；要读具体内容用 read_skill_file 或 search_skill",
        }

    def _bundle(self, name: str) -> SkillBundle:
        b = self._by_name.get(name)
        if b is None:
            raise AppError(
                f"技能 `{name}` 未绑定到本项目",
                code="skill_not_bound",
                detail={"bound": list(self._by_name)},
                hint="到项目设置绑定该技能，或先 list_skills 看有哪些可用",
            )
        return b

    async def _t_read_skill_file(
        self, skill: str, section: str | None = None, path: str | None = None
    ) -> dict[str, Any]:
        b = self._bundle(skill)
        data = skill_service.read_skill_file(b, path=path, section=section)
        self.loaded_files.append(f"{skill}:{data.get('title') or data.get('path')}")
        return data

    async def _t_search_skill(self, skill: str, keyword: str) -> dict[str, Any]:
        b = self._bundle(skill)
        data = skill_service.search_skill(b, keyword)
        if data["hits"]:
            self.loaded_files.append(f"{skill}:search({keyword})")
        return data
