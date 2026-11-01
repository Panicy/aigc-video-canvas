"""项目出入参。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    story_summary: str = ""
    status: str
    lock_version: int
    target_duration_s: int
    # 计划集数；0 = 未设定（老项目 / 不按集排产的素材型项目）
    episode_count: int = 0
    # 建项目时一并铺好的画布；走「让智能体搭」时为空
    canvas_id: str | None = None
    template: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ProjectCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    target_duration_s: int = Field(default=0, ge=0, le=7200)
    # 计划集数（短剧排产用）；0 = 未设定
    episode_count: int = Field(default=0, ge=0, le=999)
    # 起点模板：storyboard / image2video / character / blank；agent = 建空画布交给智能体
    template: str = Field(default="storyboard", max_length=24)
    aspect_ratio: str = Field(default="", max_length=8)
    segment_duration: int = Field(default=5, ge=4, le=30)
    # 七道锁（创建向导一步选完，建项目即锁死）
    lock_track: str = Field(default="", max_length=16)
    lock_source: str = Field(default="", max_length=16)
    lock_model_version: str = Field(default="", max_length=24)
    lock_delivery: str = Field(default="", max_length=8)
    lock_splice_mode: str = Field(default="", max_length=24)
    lock_style_lock: str = Field(default="", max_length=16)
    # 大脑模型：建项目时选好，之后出大纲/写正文都用它
    model: str = Field(default="", max_length=64)
    # 新建内容起点：generate 保留旧客户端行为；blank/upload 均不自动生成大纲
    initial_content: Literal["generate", "blank", "upload"] = "generate"


class ProjectListOut(BaseModel):
    total: int
    items: list[ProjectOut]


class ProjectUpdateIn(BaseModel):
    """改选题、故事总纲或名字。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    story_summary: str | None = Field(default=None, max_length=12000)


class StorySummaryIn(BaseModel):
    """按选题和已有分集大纲生成全剧故事总纲。"""

    model: str = Field(default="", max_length=64)


class WriteScriptIn(BaseModel):
    """续写剧本：从第几集起、写多少集。

    不传就是「把缺的集补齐」，前端「继续写」按钮用的就是默认值。
    overwrite=True 时连已有正文的集也重写一遍（用来把老版本按新标准重来）。

    model 是大脑模型（spark-x2.6 / deepseek-chat）——用户在界面上选哪个就用哪个，
    不传就用服务端默认。早先这里写死默认，用户在智能体页切了模型对批量重写毫无影响。
    """

    from_episode: int = Field(default=0, ge=0, le=999)
    count: int = Field(default=0, ge=0, le=40)
    overwrite: bool = False
    operation: Literal["missing", "improve", "rewrite"] = "missing"
    model: str = Field(default="", max_length=64)


class OutlineIn(BaseModel):
    """出大纲的选项。

    reset=True：先把现有大纲整批删掉再重出。模型这一轮可能少给几集，
    留着旧大纲会和新大纲混成两份，看着像重复。

    model 是大脑模型 —— 用户在界面上选了哪个就用哪个。
    """

    reset: bool = False
    model: str = Field(default="", max_length=64)


class SubjectPromptIn(BaseModel):
    """给一个角色/场景/道具生成设定图提示词。"""

    kind: str = Field(default="character", pattern="^(character|scene|prop)$")
    name: str = Field(min_length=1, max_length=64)
    desc: str = Field(default="", max_length=800)
    aspect_ratio: str = Field(default="16:9", max_length=8)


class SubjectPromptOut(BaseModel):
    prompt: str
    # skill:sd-asset-engine = 模型按技能模板写；skill-skeleton = 技能骨架本地填充（模型超时）
    source: str = "skill-skeleton"
    # 走 builtin 时的原因（超时/技能缺失…），前端据此提示可以重试
    fallback_reason: str = ""


class ScriptStatusOut(BaseModel):
    """剧本产出进度：前端据此决定要不要轮询、显示「生成中」。"""

    running: bool
    # 有大纲的集数（含只有大纲、还没写正文的）
    outlined: int = 0
    # 已有正文的集数
    written: int
    # 已通过统一正文验收的集数
    ready: int = 0
    # 已保留正文、但时长或结构仍需完善的集号
    needs_revision: list[int] = []
    planned: int
    # 还缺哪几集正文（最多列 20 个，够前端排按钮文案）
    missing: list[int] = []
    # 后台逐集队列的真实位置。不能用 written + 1 猜：项目可能已有跳号正文。
    current_episode: int | None = None
    queue_index: int = 0
    queue_total: int = 0
    # 当前集是否是首轮失败后的队尾补跑。
    retrying: bool = False
    # 本轮未通过门禁、正在等待补跑或两轮后仍失败的集号。
    failed: list[int] = []
