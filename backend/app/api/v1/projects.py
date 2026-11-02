"""项目路由。"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.deps import CurrentUser, SessionDep
from app.db.session import session_scope
from app.domain import workflow_templates as wt
from app.domain.schemas.project import (
    OutlineIn,
    ProjectCreateIn,
    ProjectListOut,
    ProjectOut,
    ProjectUpdateIn,
    ScriptStatusOut,
    StorySummaryIn,
    SubjectPromptIn,
    SubjectPromptOut,
    WriteScriptIn,
)
from app.domain.services import agent_service, asset_analysis_service, canvas_service, project_service
from app.domain.services import subject_prompt_service
from app.logging import get_logger

router = APIRouter(tags=["projects"])
log = get_logger(__name__)

# 写正文的提示词、时长口径、落库逻辑全在 script_writer_service 里 ——
# 它是技能驱动的单一实现，智能体对话（save_script 工具）和剧本页
# 「重写全部正文」共用同一份规格，不会各写一套漂移。
# 详见 app/domain/services/script_writer_service.py 的模块说明。

# 后台任务必须持有强引用，否则可能被 GC 回收导致中途静默中断（asyncio 已知陷阱）
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()
# 正在写剧本的项目：同一项目不允许两个写入任务并行（会把同一集写两遍）
_WRITING: set[str] = set()
# 正文逐集队列的实时位置和最近一次失败集，供前端准确显示
# “正在写第几集 / 哪几集正在等待补跑”。任务结束后保留最后结果，
# 下一轮写作开始时再覆盖，避免失败集瞬间退回成看不出原因的普通“大纲”。
_SCRIPT_PROGRESS: dict[str, dict[str, Any]] = {}
# 上传剧本后的 sd-asset-engine 三清单拆解独立运行，不阻塞项目创建和正文阅读。
_ASSET_ANALYZING: set[str] = set()


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _analyze_assets(user_id: str, project_id: str, model: str | None) -> None:
    from app.domain.services import activity_log

    token = activity_log.project_id_var.set(project_id)
    try:
        async with session_scope() as session:
            await project_service.get_project(session, user_id, project_id)
            await asset_analysis_service.analyze_project_assets(
                session, project_id=project_id, model=model
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("资产三清单拆解失败 project=%s: %s", project_id, exc)
        activity_log.record(
            "asset",
            "漫剧老李三清单失败",
            str(exc)[:300],
            status="fail",
            project_id=project_id,
            meta={"skill": "sd-asset-engine", "model": model or "default"},
        )
    finally:
        activity_log.project_id_var.reset(token)
        _ASSET_ANALYZING.discard(project_id)


def estimate_script_seconds(text: str) -> int:
    """粗估一集多长。转发到共享服务，规格只有一份。"""
    from app.domain.services import script_writer_service

    return script_writer_service.estimate_seconds(text)


def count_dialogue_chars(text: str) -> int:
    """数一集里台词的总字数。转发到共享服务，口径只有一份。"""
    from app.domain.services import script_writer_service

    return script_writer_service.count_dialogue_chars(text)


async def _compose_story_summary(
    client: Any,
    *,
    name: str,
    description: str,
    total_episodes: int,
    episode_context: str = "",
) -> str:
    """按漫剧老李编剧链生成项目级故事总纲。"""
    from app.domain.services import script_writer_service

    skill_brief = script_writer_service.build_brief()
    response = await client.complete(
        [
            {
                "role": "system",
                "content": (
                    "你正在执行 sd-script-engine 的全剧开发阶段。只输出故事总纲，不写分集正文。\n"
                    "必须用下面五个标题：\n"
                    "【全剧故事】用 350~700 字讲清开端、升级、关键转折、高潮和结局，事件之间要有因果。\n"
                    "【主角目标】一句话写清外在目标与内在缺口。\n"
                    "【核心冲突】一句话写清对手、阻力和失败代价。\n"
                    "【阶段推进】按起局/升级/反转/决战列四条，每条说明剧情发生了什么变化。\n"
                    "【人物关系】列 3~6 个核心人物与主角的关系变化。\n"
                    "不要解释任务，不要输出分集列表，不要发散新的题材。"
                    + (f"\n\n项目安装的技能规范如下，冲突时以它为准：\n{skill_brief}" if skill_brief else "")
                ),
            },
            {
                "role": "user",
                "content": (
                    f"项目：《{name}》\n计划：{total_episodes} 集\n"
                    f"选题：{description or '未填写，请结合项目名和已有分集梳理，不要凭空换题材'}\n"
                    + (f"\n已有分集钩子（用于归纳全剧，不要逐条复述）：\n{episode_context}" if episode_context else "")
                ),
            },
        ],
        temperature=0.55,
        label="生成故事总纲",
    )
    text = (response.content or "").strip()
    if len(text) < 80:
        raise RuntimeError("模型没有生成有效的故事总纲")
    return text[:12000]


async def _generate_outline(
    user_id: str,
    project_id: str,
    name: str,
    total_episodes: int,
    target_duration_s: int,
    description: str = "",
    force: bool = False,
    model: str | None = None,
) -> None:
    """只出大纲：一句全剧核心冲突 + 每集一行「标题｜钩子」。

    落库成 status='outline' 的空壳集（只有集号/标题/钩子，没有场和节拍）——
    建项目后的第一站。用户在这份大纲上确认选题、改走向，觉得对了再花时间写正文。
    已有正文的集不会被覆盖（force 也只重生成大纲态的集）。
    """
    import re

    from sqlalchemy import select

    from app.domain.models.project import Project
    from app.domain.models.script import ScriptEpisode
    from app.domain.models.user import AppUser
    from app.domain.services import activity_log, agent_service, script_service

    if project_id in _WRITING:
        log.info("出大纲：项目 %s 已有任务在跑，本次跳过", project_id)
        return

    _WRITING.add(project_id)
    activity_token = activity_log.project_id_var.set(project_id)
    try:
        async with session_scope() as s:
            user = (await s.scalars(select(AppUser).where(AppUser.id == user_id))).first()
            if user is None:
                return

            rows = (
                await s.scalars(
                    select(ScriptEpisode).where(ScriptEpisode.project_id == project_id)
                )
            ).all()
            existing = {r.episode_no: r for r in rows}
            if not force and all(n in existing for n in range(1, total_episodes + 1)):
                log.info("出大纲：项目 %s 大纲已齐，跳过", project_id)
                return

            # 已经有正文的集不重写大纲，接着往后排
            written = sorted(
                (r for r in rows if r.status != "outline"), key=lambda r: r.episode_no
            )
            taken = {r.episode_no for r in written}
            first_missing = next(
                (n for n in range(1, total_episodes + 1) if n not in taken), total_episodes + 1
            )
            if first_missing > total_episodes:
                log.info("出大纲：项目 %s 全部集已有正文，跳过", project_id)
                return
            written_line = "".join(
                f"第{r.episode_no}集《{r.title}》{('：' + r.logline) if r.logline else ''}\n"
                for r in written
            )
            # 已有正文的角色名必须沿用，否则续写的大纲会换一批人（阿蛮 vs 林小满）
            cast_names: list[str] = []
            for r in written:
                for c in r.cast_json or []:
                    if isinstance(c, dict):
                        nm = str(c.get("name") or "").strip()
                        if nm and nm not in cast_names:
                            cast_names.append(nm)
            cast_line = (
                "已有角色（必须沿用这些名字，不要改名）：" + "、".join(cast_names[:14]) + "\n"
                if cast_names
                else ""
            )

            from app.domain.models.skill import AgentSession

            convo = (
                await s.scalars(
                    select(AgentSession)
                    .where(
                        AgentSession.project_id == project_id,
                        AgentSession.title == f"选题与大纲 · {name}"[:160],
                    )
                    .limit(1)
                )
            ).first()
            if convo is None:
                convo = await agent_service.create_session(
                    s, user, project_id, title=f"选题与大纲 · {name}", model=model
                )
            elif model:
                convo.model = model
            brief = (
                f"《{name}》——{total_episodes} 集漫剧，每集约 {target_duration_s} 秒。\n"
                f"选题：{description or '（未提供，请根据项目名提出一个明确、可连续推进的故事方向）'}\n"
                + cast_line
                + (f"已有正文（不要重写，要顺着往下接）：\n{written_line}" if written_line else "")
            )
            await agent_service._append(s, convo.id, role="user", content=brief)
            await s.commit()

            client = await agent_service._client_for(s, model)
            # 一次要 40 集大纲会撞 120s 超时：按 10 集一组、两组并发
            plan_nos = list(range(first_missing, total_episodes + 1))
            chunks = [plan_nos[i : i + 10] for i in range(0, len(plan_nos), 10)]
            sem = asyncio.Semaphore(2)
            from app.domain.services import script_writer_service

            skill_brief = script_writer_service.build_brief()
            project = await s.get(Project, project_id)
            story_summary = project.story_summary if project is not None else ""
            if not story_summary:
                try:
                    story_summary = await _compose_story_summary(
                        client,
                        name=name,
                        description=description,
                        total_episodes=total_episodes,
                        episode_context=written_line[:6000],
                    )
                    if project is not None:
                        project.story_summary = story_summary
                        await s.commit()
                except Exception as exc:  # noqa: BLE001
                    log.warning("出大纲：故事总纲生成失败（继续生成分集）%s", exc)
            if story_summary:
                brief += f"\n故事总纲（分集必须沿用）：\n{story_summary}\n"
            outline_system = (
                "你正在执行 sd-script-engine 的分集规划阶段。只输出大纲，不要写剧本正文、不要解释。\n"
                "每行一集，格式严格是「第N集：标题｜钩子」，钩子 20~35 字且必须留悬念。\n"
                "每集要推进因果链，不能只换地点重复同一冲突；后集承接前集出口。\n"
                + (f"\n以下是项目安装的技能规范，冲突时以它为准：\n{skill_brief}" if skill_brief else "")
            )

            async def gen_chunk(nos: list[int]) -> str:
                lo, hi = nos[0], nos[-1]
                async with sem:
                    for attempt in (1, 2):
                        try:
                            r = await client.complete(
                                [
                                    {"role": "system", "content": outline_system},
                                    {
                                        "role": "user",
                                        "content": (
                                            f"{brief}\n\n请只给第 {lo} 集到第 {hi} 集出大纲，"
                                            f"集号从 {lo} 连到 {hi}，一集一行，不要遗漏、不要多出。"
                                        ),
                                    },
                                ],
                                temperature=0.75,
                                label=f"生成分集大纲 · 第{lo}-{hi}集",
                            )
                            return (r.content or "").strip()
                        except Exception as exc:  # noqa: BLE001
                            log.warning(
                                "出大纲：第 %s~%s 集第 %s 次失败 %s", lo, hi, attempt, exc
                            )
                    return ""

            texts = await asyncio.gather(*[gen_chunk(c) for c in chunks])
            text = "\n".join(t for t in texts if t).strip()
            if not text:
                await agent_service._append(
                    s, convo.id, role="assistant",
                    content="大纲没写出来（模型超时），点「重新生成大纲」再试。",
                )
                await s.commit()
                return

            concept = ""
            items: list[tuple[int, str, str]] = []
            for raw in text.splitlines():
                line = raw.strip().strip("*#").strip()
                if not line:
                    continue
                m = re.match(r"^第\s*(\d+)\s*集\s*[：:、.\-]?\s*(.+)$", line)
                if not m:
                    if not concept and not items:
                        concept = line[:200]
                    continue
                no = int(m.group(1))
                rest = m.group(2).strip()
                title, hook = rest, ""
                for sep in ("｜", "|"):
                    if sep in rest:
                        title, hook = rest.split(sep, 1)
                        break
                items.append((no, title.strip(" 《》")[:120], hook.strip()[:400]))

            if not items:
                await agent_service._append(
                    s, convo.id, role="assistant",
                    content="大纲没解析出集数，原样返回如下，可点「重新生成大纲」再试：\n\n" + text[:800],
                )
                await s.commit()
                return

            made: list[str] = []
            for no, title, hook in items:
                if no < 1 or no > total_episodes:
                    continue
                # 已经写了正文的集不动，免得把正文标题冲掉
                row = existing.get(no)
                if row is not None and row.status != "outline":
                    continue
                await script_service.upsert_episode(
                    s,
                    user.id,
                    project_id,
                    {
                        "episode_no": no,
                        "title": title or f"第{no}集",
                        "logline": hook or "（本集钩子待补）",
                        "target_duration_s": target_duration_s,
                        "status": "outline",
                    },
                )
                made.append(f"第{no}集《{title}》")

            await agent_service._append(
                s,
                convo.id,
                role="assistant",
                content=(
                    (f"全剧核心冲突：{concept}\n\n" if concept else "")
                    + f"大纲已就绪（{len(made)} 集）：\n{text[:2000]}"
                ),
            )
            await s.commit()
            log.info("出大纲完成 project=%s -> %s 集", project_id, len(made))
    except Exception as exc:  # noqa: BLE001
        log.warning("出大纲失败 project=%s: %s", project_id, exc)
    finally:
        activity_log.project_id_var.reset(activity_token)
        _WRITING.discard(project_id)


async def _auto_produce_script(
    user_id: str,
    project_id: str,
    name: str,
    total_episodes: int,
    target_duration_s: int,
    description: str = "",
    story_summary: str = "",
    start_no: int = 1,
    max_count: int | None = None,
    overwrite: bool = False,
    selected_nos: list[int] | None = None,
    operation: str = "missing",
    model: str | None = None,
) -> None:
    """后台写剧本：排好集号后，严格逐集向智能体发送并逐集落库。

    每一集都是独立的 LLM 请求，只携带故事总纲、本集大纲和相邻集的精简连续性，
    不携带其他集正文。上一集完成并验收后才发送下一集，避免多集并发挤占模型导致超时。

    start_no / max_count 决定这一段写哪几集；overwrite=True 时已有正文的集也重写
    （同集号整集覆盖，不会多出一集），用来把旧时长的老版本按新标准重来。

    model 是大脑模型：用户在界面上选了哪个就用哪个，不再写死默认值。
    """
    from sqlalchemy import select

    from app.domain.models.script import ScriptEpisode
    from app.domain.models.user import AppUser
    from app.domain.services import activity_log, agent_service, script_service, script_writer_service

    if project_id in _WRITING:
        log.info("自动出剧本：项目 %s 已有写入任务在跑，本次跳过", project_id)
        return

    _WRITING.add(project_id)
    activity_token = activity_log.project_id_var.set(project_id)
    try:
        async with session_scope() as s:
            user = (await s.scalars(select(AppUser).where(AppUser.id == user_id))).first()
            if user is None:
                return

            convo = await agent_service.create_session(
                s, user, project_id, title=f"自动出剧本 · {name}", model=model
            )
            brief = (
                f"为《{name}》创作 {total_episodes} 集项目剧本，每集目标约 {target_duration_s} 秒。\n"
                f"选题：{description or '（项目暂未填写选题，请严格沿用已确认大纲与现有角色）'}"
                + (f"\n故事总纲（全剧因果与结局约束，必须沿用）：\n{story_summary}" if story_summary else "")
            )
            await agent_service._append(s, convo.id, role="user", content=brief)
            await s.commit()

            # 只跳过「已经有正文」的集：status='outline' 的只有大纲，还得写正文
            rows = (
                await s.scalars(
                    select(ScriptEpisode).where(ScriptEpisode.project_id == project_id)
                )
            ).all()
            existing = (
                set()
                if overwrite
                else {r.episode_no for r in rows if r.status != "outline"}
            )
            # 所有集的标题和钩子都保留：本集用作写作目标，相邻集只作为精简连续性摘要。
            hints = {
                r.episode_no: (r.title, r.logline)
                for r in rows
                if r.title
            }
            # overwrite 时旧正文的钩子留着兜底：模型没写钩子，别把大纲里那句冲成空
            old_loglines = {r.episode_no: r.logline for r in rows if r.logline}
            end_no = total_episodes if max_count is None else min(
                total_episodes, start_no + max_count - 1
            )
            plan = (
                sorted({n for n in (selected_nos or []) if 1 <= n <= total_episodes})
                if selected_nos is not None
                else [n for n in range(start_no, end_no + 1) if n not in existing]
            )
            if not plan:
                log.info("自动出剧本：项目 %s 第 %s~%s 集都已有正文", project_id, start_no, end_no)
                await agent_service._append(
                    s, convo.id, role="assistant",
                    content=f"第 {start_no}~{end_no} 集都已经有正文了，没有需要补写的。",
                )
                await s.commit()
                return

            _SCRIPT_PROGRESS[project_id] = {
                "current_episode": plan[0],
                "queue_index": 0,
                "queue_total": len(plan),
                "failed": [],
            }

            client = await agent_service._client_for(s, model)
            selected_model = client.model

            # 技能驱动的系统提示词：sd-script-engine 的原文 + 平台时长口径
            system_prompt = script_writer_service.build_system_prompt(
                target_duration_s, script_writer_service.build_brief()
            )
            existing_texts: dict[int, str] = {}
            if operation == "improve":
                by_no = {r.episode_no: r for r in rows}
                for ep_no in plan:
                    row = by_no.get(ep_no)
                    if row is None:
                        continue
                    detail = await script_service.get_episode_detail(s, project_id, row.id)
                    existing_texts[ep_no] = script_writer_service.render_episode_text(detail)

            # 没有大纲的集才现编：给了大纲就按大纲写，别另起一套
            outline = ""
            if len(plan) > 1 and not hints:
                try:
                    out = await client.complete(
                        [
                            {"role": "system", "content": "你是短剧策划。只输出分集钩子清单，一行一集。"},
                            {
                                "role": "user",
                                "content": (
                                    f"{brief}\n\n为第 {start_no}~{end_no} 集各写一句话钩子"
                                    "（20~35 字，必须留悬念），一行一集，格式「第N集：钩子」。不要写别的。"
                                ),
                            },
                        ],
                        temperature=0.7,
                        label=f"生成正文前分集钩子 · 第{start_no}-{end_no}集",
                    )
                    outline = (out.content or "").strip()[:3000]
                except Exception as exc:  # noqa: BLE001
                    log.warning("自动出剧本：大纲生成失败（不影响正文）%s", exc)


            done: list[str] = []
            failed: set[int] = set()
            # 首轮不因单集失败阻塞后续集；失败集统一追加到队尾自动补跑一次。
            # 这样既不会卡死整批，也不会一路往后跑后留下无人处理的断档。
            queue = list(plan)
            attempts: dict[int, int] = {}

            def continuity_for(ep_no: int) -> str:
                """只给相邻集大纲，不把其他集正文塞入当前请求。"""
                lines: list[str] = []
                previous = hints.get(ep_no - 1)
                following = hints.get(ep_no + 1)
                if previous:
                    lines.append(f"上一集《{previous[0]}》：{previous[1]}")
                if following:
                    lines.append(f"下一集《{following[0]}》：{following[1]}")
                return "\n".join(lines)

            index = 0
            while index < len(queue):
                ep_no = queue[index]
                index += 1
                attempt_no = attempts.get(ep_no, 0) + 1
                attempts[ep_no] = attempt_no
                progress = _SCRIPT_PROGRESS[project_id]
                progress["current_episode"] = ep_no
                progress["queue_index"] = index
                progress["queue_total"] = len(queue)
                progress["retrying"] = attempt_no > 1
                activity_log.record(
                    "script",
                    f"单集正文{'补跑' if attempt_no > 1 else '任务'} · 第{ep_no}集",
                    f"队列进度 {index}/{len(queue)} · 当前只发送第 {ep_no} 集 · "
                    f"第 {attempt_no}/2 轮 · 目标 {target_duration_s} 秒",
                    status="pending",
                    meta={
                        "episode_no": ep_no,
                        "queue_index": index,
                        "queue_total": len(queue),
                        "attempt_no": attempt_no,
                        "mode": "sequential_single_episode",
                        "skill": "sd-script-engine",
                        "target_duration_s": target_duration_s,
                        "model": selected_model,
                    },
                )
                await agent_service._append(
                    s,
                    convo.id,
                    role="user",
                    content=(
                        f"【单集任务 {index}/{len(queue)} · 第 {attempt_no}/2 轮】只生成第 {ep_no} 集正文。"
                        f"本集目标约 {target_duration_s} 秒，按 sd-script-engine 验收；"
                        "不要生成其他集正文。"
                    ),
                )
                await s.commit()

                text, quality_warning = await script_writer_service.write_episode(
                    s,
                    model=model,
                    episode_no=ep_no,
                    total_episodes=total_episodes,
                    target_duration_s=target_duration_s,
                    brief=brief,
                    outline=outline,
                    hint=hints.get(ep_no),
                    continuity_context=continuity_for(ep_no),
                    system_prompt=system_prompt,
                    existing_text=existing_texts.get(ep_no, ""),
                    operation=operation,
                    # 队尾补跑是一次新的创作机会，最多再做一轮定向修订；
                    # 不重复完整三版，避免单个顽固集拖住整批数分钟。
                    max_versions=2 if attempt_no > 1 else 3,
                )
                if not text:
                    failed.add(ep_no)
                    scheduled_retry = attempt_no < 2
                    if scheduled_retry:
                        queue.append(ep_no)
                    progress["queue_total"] = len(queue)
                    progress["failed"] = sorted(failed)
                    activity_log.record(
                        "script",
                        f"单集正文失败 · 第{ep_no}集",
                        (quality_warning or "模型返回空正文")
                        + (" · 已排到队尾自动补跑" if scheduled_retry else " · 两轮均未通过，等待手动重试"),
                        status="fail",
                        meta={
                            "episode_no": ep_no,
                            "queue_index": index,
                            "queue_total": len(queue),
                            "attempt_no": attempt_no,
                            "scheduled_retry": scheduled_retry,
                            "mode": "sequential_single_episode",
                            "skill": "sd-script-engine",
                            "model": selected_model,
                        },
                    )
                    await agent_service._append(
                        s, convo.id, role="assistant",
                        content=(
                            f"第 {ep_no} 集本轮未通过（{quality_warning or '空回复'}）"
                            + ("，已排到队尾自动补跑一次。" if scheduled_retry else "，两轮均未通过，可点「继续写」再补这一集。")
                        ),
                    )
                    await s.commit()
                    continue

                # 落库走共享服务：解析 → 拼 payload → upsert，与智能体的
                # save_script 工具同一条路径，解析口径只有一份。
                res = await script_writer_service.persist_episode(
                    s,
                    owner_id=user.id,
                    project_id=project_id,
                    text=text,
                    episode_no=ep_no,
                    target_duration_s=target_duration_s,
                    logline=old_loglines.get(ep_no, ""),
                )
                if not res["ok"]:
                    failed.add(ep_no)
                    scheduled_retry = attempt_no < 2
                    if scheduled_retry:
                        queue.append(ep_no)
                    progress["queue_total"] = len(queue)
                    progress["failed"] = sorted(failed)
                    log.warning("自动出剧本：第 %s 集落库失败 %s", ep_no, res["error"])
                    activity_log.record(
                        "script",
                        f"单集正文落库失败 · 第{ep_no}集",
                        res["error"],
                        status="fail",
                        meta={
                            "episode_no": ep_no,
                            "queue_index": index,
                            "queue_total": len(queue),
                            "attempt_no": attempt_no,
                            "scheduled_retry": scheduled_retry,
                            "mode": "sequential_single_episode",
                            "skill": "sd-script-engine",
                            "model": selected_model,
                        },
                    )
                    await agent_service._append(
                        s, convo.id, role="assistant",
                        content=(
                            f"第 {ep_no} 集落库失败（{res['error']}）"
                            + ("，已排到队尾自动补跑一次。" if scheduled_retry else "，两轮均未通过，可点「继续写」再补这一集。")
                        ),
                    )
                    await s.commit()
                    continue

                ep = res["episode"]
                scenes = ep["scenes"]
                beats = ep["beats"]
                quality = res.get("quality") or {}
                ready = bool(quality.get("ok"))
                failed.discard(ep_no)
                progress["failed"] = sorted(failed)
                done.append(
                    f"第{ep_no}集《{ep['title']}》{scenes}场{beats}拍"
                    + ("" if ready else "（待完善）")
                )
                activity_log.record(
                    "script",
                    f"单集正文{'完成' if ready else '已保存待完善'} · 第{ep_no}集",
                    (
                        f"《{ep['title']}》· {scenes} 场 / {beats} 个节拍"
                        + (f" · {quality_warning}" if quality_warning else "")
                        + " · 下一集将在本集落库后单独发送"
                    ),
                    status="ok" if ready else "info",
                    meta={
                        "episode_no": ep_no,
                        "queue_index": index,
                        "queue_total": len(queue),
                        "attempt_no": attempt_no,
                        "mode": "sequential_single_episode",
                        "skill": "sd-script-engine",
                        "scenes": scenes,
                        "beats": beats,
                        "model": selected_model,
                        "quality": quality,
                        "quality_warning": quality_warning,
                    },
                )
                await agent_service._append(
                    s,
                    convo.id,
                    role="assistant",
                    content=(
                        f"第 {ep_no} 集《{ep['title']}》已落库：{scenes} 场 / {beats} 个节拍"
                        + ("，状态为待完善。\n\n" if not ready else "。\n\n")
                        + f"{text[:1200]}"
                    ),
                )
                await s.commit()
                log.info("自动出剧本：第 %s 集《%s》落库 %s 场 %s 拍", ep_no, ep["title"], scenes, beats)

            await agent_service._append(
                s,
                convo.id,
                role="assistant",
                content=(
                    "剧本写完："
                    + ("；".join(done) if done else "无产出，请检查模型配置")
                    + (f"。两轮后仍未完成：{sorted(failed)}" if failed else "")
                ),
            )
            await s.commit()
            log.info("自动出剧本完成 project=%s -> %s", project_id, done)
    except Exception as exc:  # noqa: BLE001
        log.warning("自动出剧本失败 project=%s: %s", project_id, exc)
    finally:
        activity_log.project_id_var.reset(activity_token)
        _WRITING.discard(project_id)
        progress = _SCRIPT_PROGRESS.get(project_id)
        if progress is not None:
            progress["current_episode"] = None
            progress["retrying"] = False
            progress["failed"] = sorted(set(progress.get("failed") or []))


@router.get("/workflow-templates")
async def workflow_templates(user: CurrentUser) -> dict:
    """新建项目可选的起点。前端只渲染，不写死文案。"""
    return {
        "items": [
            *wt.describe(),
            {
                "key": wt.AGENT_MODE,
                "label": "让智能体搭",
                "hint": "说一句需求，它把节点和连线铺好",
                "desc": "建一张空画布并直接打开智能体，用自然语言搭工作流。",
                "node_count": 0,
            },
        ]
    }


@router.get("/projects", response_model=ProjectListOut)
async def list_projects(
    user: CurrentUser,
    session: SessionDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ProjectListOut:
    rows, total = await project_service.list_projects(
        session, user.id, limit=limit, offset=offset
    )
    return ProjectListOut(
        total=total, items=[ProjectOut.model_validate(r) for r in rows]
    )


@router.post("/projects", response_model=ProjectOut, status_code=201)
async def create_project(
    payload: ProjectCreateIn, user: CurrentUser, session: SessionDep
) -> ProjectOut:
    """建项目 + 按起点模板铺好画布，一次到位。

    之前是前端建完项目再点一次「加节点」才出现画布，中间那次失败就留下空壳项目。
    现在画布跟着项目一起建：`canvas_id` 直接带回，前端跳过去就有内容。
    """
    # 画幅是用户在新建流程里亲手选的（B 锁），先填进锁里；没锁完仍是 draft
    # 七道锁全部写入（创建向导一步选完）
    locks_prefill = {
        "track": payload.lock_track,
        "source": payload.lock_source,
        "model_version": payload.lock_model_version,
        "aspect_ratio": payload.aspect_ratio,
        "delivery": payload.lock_delivery,
        "splice_mode": payload.lock_splice_mode,
        "style_lock": payload.lock_style_lock,
    }
    project = await project_service.create_project(
        session,
        user.id,
        name=payload.name,
        description=payload.description,
        target_duration_s=payload.target_duration_s,
        episode_count=payload.episode_count,
        locks_prefill=locks_prefill,
    )

    # 验证并冻结七道锁（设 status=locked）
    if payload.episode_count > 0 and payload.initial_content != "upload":
        from app.domain.services import lock_service
        await lock_service.set_locks(
            session, user.id, project.id, locks_prefill,
            target_duration_s=payload.target_duration_s,
        )

    canvas = None
    if payload.template != wt.AGENT_MODE:
        doc, label = wt.build_doc(
            payload.template,
            aspect_ratio=payload.aspect_ratio,
            segment_duration=payload.segment_duration,
        )
        canvas = await canvas_service.create_canvas(
            session,
            user,
            project.id,
            name=label,
            doc=doc,
            origin="template",
            note=f"template:{payload.template}",
        )

    out = ProjectOut.model_validate(project)
    out.canvas_id = canvas.id if canvas else None
    out.template = payload.template

    # 建完项目先只出大纲（全部集数的一句话钩子），正文等用户确认了再写 ——
    # 「先对方向，再花时间」；40 集正文一次写要半小时以上，方向错了就白烧
    if payload.episode_count > 0 and payload.initial_content == "generate":
        _spawn(
            _generate_outline(
                user.id,
                project.id,
                project.name,
                payload.episode_count,
                payload.target_duration_s or 90,
                payload.description,
                model=payload.model or None,
            )
        )

    return out


async def _episode_rows(session: Any, project_id: str) -> list[tuple[int, str]]:
    """返回 [(集号, 有效状态)]，旧正文也按当前时长标准重新判定。"""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.domain.models.script import ScriptEpisode, ScriptScene
    from app.domain.services import script_writer_service

    rows = (
        await session.scalars(
            select(ScriptEpisode)
            .where(ScriptEpisode.project_id == project_id)
            .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
        )
    ).all()
    result: list[tuple[int, str]] = []
    for episode in rows:
        status = str(episode.status)
        if status != "outline":
            beats = [beat for scene in episode.scenes for beat in scene.beats]
            report = script_writer_service.quality_report_from_metrics(
                est_seconds=sum(int(beat.est_seconds or 0) for beat in beats),
                target_duration_s=int(episode.target_duration_s or 0),
                scene_count=len(episode.scenes),
                beat_count=len(beats),
                dialogue_chars=sum(
                    len(beat.dialogue or "") for beat in beats if beat.kind == "dialogue"
                ),
            )
            if not report["ok"]:
                status = "needs_revision"
        result.append((int(episode.episode_no), status))
    return result


async def _drop_outline_episodes(session: Any, project_id: str) -> int:
    """删掉所有「只有大纲」的集（status='outline'），返回删了几集。

    实现在 script_service 里 —— 智能体的 clear_outline 工具走的是同一个函数，
    不然两边行为会慢慢跑偏。
    """
    from app.domain.services import script_service

    return await script_service.clear_outline(session, project_id)


@router.get("/projects/{project_id}/script-status", response_model=ScriptStatusOut)
async def script_status(
    project_id: str, user: CurrentUser, session: SessionDep
) -> ScriptStatusOut:
    """剧本进度：大纲几集、正文几集、后台是不是正在跑。"""
    project = await project_service.get_project(session, user.id, project_id)
    rows = await _episode_rows(session, project_id)
    written_nos = {no for no, st in rows if st != "outline"}
    revision_nos = sorted(no for no, st in rows if st == "needs_revision")
    ready_nos = {no for no, st in rows if st not in {"outline", "needs_revision"}}
    planned = project.episode_count or 0
    missing = [n for n in range(1, planned + 1) if n not in written_nos]
    progress = _SCRIPT_PROGRESS.get(project_id, {})
    return ScriptStatusOut(
        running=project_id in _WRITING,
        outlined=len(rows),
        written=len(written_nos),
        ready=len(ready_nos),
        needs_revision=revision_nos,
        planned=planned,
        missing=missing[:20],
        current_episode=progress.get("current_episode"),
        queue_index=int(progress.get("queue_index") or 0),
        queue_total=int(progress.get("queue_total") or 0),
        failed=list(progress.get("failed") or []),
        retrying=bool(progress.get("retrying")),
    )


@router.post("/projects/{project_id}/write-script", response_model=ScriptStatusOut)
async def write_script(
    project_id: str,
    payload: WriteScriptIn,
    user: CurrentUser,
    session: SessionDep,
) -> ScriptStatusOut:
    """写正文（后台跑）：默认「把缺正文的集补齐」，一次最多 40 集。

    overwrite=True：已有正文的集也重写（同集号整集覆盖场/拍），
    用来把早先按旧时长写的集按新标准重来。
    """
    project = await project_service.get_project(session, user.id, project_id)
    if project.status != "locked":
        raise HTTPException(status_code=409, detail="七道锁没锁完，不能写剧本")
    if not project.story_summary.strip():
        raise HTTPException(status_code=409, detail="请先生成并确认故事总纲，再写分集正文")
    # 后台任务启动前就验证模型、供应商启用状态和 Key。此前无效模型要等后台
    # 静默失败后才在日志里出现，用户会误以为切换没有生效。
    requested_model = payload.model or None
    await agent_service._client_for(session, requested_model)

    rows = await _episode_rows(session, project_id)
    outlined = len(rows)
    written_nos = {no for no, st in rows if st != "outline"}
    revision_nos = sorted(no for no, st in rows if st == "needs_revision")
    ready_nos = {no for no, st in rows if st not in {"outline", "needs_revision"}}
    planned = project.episode_count or 0
    if planned <= 0:
        raise HTTPException(status_code=400, detail="项目没设计划集数")

    missing = [n for n in range(1, planned + 1) if n not in written_nos]
    operation = "rewrite" if payload.overwrite else payload.operation
    selected_nos: list[int] | None = None
    if operation == "improve":
        selected_nos = revision_nos
    if operation == "missing":
        # 缺集可能不连续，例如已有 1、2、3、13 集。直接传完整缺集清单，
        # 不能用“首个缺集 + 缺集数量”拼区间，否则会漏掉末尾集数。
        selected_nos = missing
    if operation == "rewrite":
        selected_nos = list(
            range(payload.from_episode or 1, min(planned, (payload.from_episode or 1) + (payload.count or planned) - 1) + 1)
        )

    if operation == "improve" and not revision_nos:
        return ScriptStatusOut(
            running=False, outlined=outlined, written=len(written_nos), ready=len(ready_nos),
            needs_revision=[], planned=planned, missing=missing[:20]
        )
    if operation == "missing" and not missing:
        return ScriptStatusOut(
            running=False, outlined=outlined, written=len(written_nos), ready=len(ready_nos),
            needs_revision=revision_nos, planned=planned
        )
    if project_id in _WRITING:
        return ScriptStatusOut(
            running=True, outlined=outlined, written=len(written_nos),
            ready=len(ready_nos), needs_revision=revision_nos,
            planned=planned, missing=missing[:20],
        )

    if operation == "rewrite":
        # 重写：从第 1 集起，默认全量
        start_no = payload.from_episode or 1
        count = payload.count or planned
    elif operation == "missing":
        start_no = payload.from_episode or missing[0]
        count = payload.count or len([n for n in missing if n >= start_no])
    else:
        start_no = revision_nos[0]
        count = len(revision_nos)
    count = max(1, min(count, 40))

    _spawn(
        _auto_produce_script(
            user.id,
            project_id,
            project.name,
            planned,
            project.target_duration_s or 90,
            project.description or "",
            project.story_summary or "",
            start_no=start_no,
            max_count=count,
            overwrite=operation in {"improve", "rewrite"},
            selected_nos=selected_nos,
            operation=operation,
            model=requested_model,
        )
    )
    return ScriptStatusOut(
        running=True, outlined=outlined, written=len(written_nos),
        ready=len(ready_nos), needs_revision=revision_nos,
        planned=planned, missing=missing[:20],
        current_episode=selected_nos[0] if selected_nos else start_no,
        queue_index=1,
        queue_total=len(selected_nos) if selected_nos else count,
    )


@router.post("/projects/{project_id}/outline", response_model=ScriptStatusOut)
async def regenerate_outline(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: OutlineIn | None = None,
) -> ScriptStatusOut:
    """重新出大纲：改了选题就点这个。

    reset=True（前端默认）：先把现有大纲整批删掉，再重新生成。不这么做的话，
    模型这一轮少给几集，旧大纲就留在原地，和新大纲混成两份、看着像重复。
    已有正文的集两种情况下都不会被覆盖。
    """
    project = await project_service.get_project(session, user.id, project_id)
    planned = project.episode_count or 0
    if planned <= 0:
        raise HTTPException(status_code=400, detail="项目没设计划集数")

    requested_model = payload.model if payload and payload.model else None
    await agent_service._client_for(session, requested_model)

    if project_id in _WRITING:
        # 正在跑就别再插一脚，免得同一集写两遍
        rows = await _episode_rows(session, project_id)
        written_nos = {no for no, st in rows if st != "outline"}
        return ScriptStatusOut(
            running=True,
            outlined=len(rows),
            written=len(written_nos),
            planned=planned,
            missing=[n for n in range(1, planned + 1) if n not in written_nos][:20],
        )

    if payload and payload.reset:
        removed = await _drop_outline_episodes(session, project_id)
        log.info("重出大纲前清空 project=%s 删除 %s 集", project_id, removed)

    _spawn(
        _generate_outline(
            user.id,
            project_id,
            project.name,
            planned,
            project.target_duration_s or 90,
            project.description or "",
            force=True,
            model=requested_model,
        )
    )
    rows = await _episode_rows(session, project_id)
    written_nos = {no for no, st in rows if st != "outline"}
    return ScriptStatusOut(
        running=True,
        outlined=len(rows),
        written=len(written_nos),
        planned=planned,
        missing=[n for n in range(1, planned + 1) if n not in written_nos][:20],
    )


@router.delete("/projects/{project_id}/outline", response_model=ScriptStatusOut)
async def clear_outline(
    project_id: str, user: CurrentUser, session: SessionDep
) -> ScriptStatusOut:
    """移除全部大纲。只删只有大纲的集，有正文的集不动。

    改选题之前先把上一版大纲清掉是个干净做法：清干净了再点「重新生成大纲」，
    不会出现新旧两批集号交错的重复感。
    """
    project = await project_service.get_project(session, user.id, project_id)
    if project_id in _WRITING:
        raise HTTPException(status_code=409, detail="后台正在生成，等这一轮跑完再清空")

    removed = await _drop_outline_episodes(session, project_id)
    log.info("清空大纲 project=%s 删除 %s 集", project_id, removed)

    rows = await _episode_rows(session, project_id)
    written_nos = {no for no, st in rows if st != "outline"}
    planned = project.episode_count or 0
    return ScriptStatusOut(
        running=False,
        outlined=len(rows),
        written=len(written_nos),
        planned=planned,
        missing=[n for n in range(1, planned + 1) if n not in written_nos][:20],
    )


@router.patch("/projects/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: str,
    payload: ProjectUpdateIn,
    user: CurrentUser,
    session: SessionDep,
) -> ProjectOut:
    """改选题 / 名字：选题是剧本的源头，必须能改。"""
    project = await project_service.update_project(
        session,
        user.id,
        project_id,
        name=payload.name,
        description=payload.description,
        story_summary=payload.story_summary,
    )
    return ProjectOut.model_validate(project)


@router.post("/projects/{project_id}/story-summary", response_model=ProjectOut)
async def generate_story_summary(
    project_id: str,
    payload: StorySummaryIn,
    user: CurrentUser,
    session: SessionDep,
) -> ProjectOut:
    """根据选题和现有分集钩子生成可编辑的全剧故事总纲。"""
    from sqlalchemy import select

    from app.domain.models.script import ScriptEpisode
    from app.domain.services import activity_log
    from app.errors import AppError

    project = await project_service.get_project(session, user.id, project_id)
    rows = list(
        await session.scalars(
            select(ScriptEpisode)
            .where(ScriptEpisode.project_id == project_id)
            .order_by(ScriptEpisode.episode_no)
        )
    )
    episode_context = "\n".join(
        f"第{row.episode_no}集《{row.title}》：{row.logline}" for row in rows if row.title or row.logline
    )[:9000]
    client = await agent_service._client_for(session, payload.model or None)
    activity_log.record("llm", "生成故事总纲", f"《{project.name}》 · {len(rows)} 集分集参考", status="pending", project_id=project_id)
    activity_token = activity_log.project_id_var.set(project_id)
    try:
        summary = await _compose_story_summary(
            client,
            name=project.name,
            description=project.description,
            total_episodes=project.episode_count or len(rows),
            episode_context=episode_context,
        )
    except Exception as exc:  # noqa: BLE001
        activity_log.record("llm", "故事总纲生成失败", str(exc)[:160], status="fail", project_id=project_id)
        raise AppError(
            "故事总纲生成失败，请稍后重试",
            code="story_summary_failed",
            http_status=502,
            detail=str(exc)[:300],
        ) from exc
    finally:
        activity_log.project_id_var.reset(activity_token)
    project = await project_service.update_project(
        session, user.id, project_id, story_summary=summary
    )
    activity_log.record("llm", "故事总纲生成完成", f"{len(summary)} 字 · 已写入项目", status="ok", project_id=project_id)
    return ProjectOut.model_validate(project)


@router.post("/projects/{project_id}/subject-prompt", response_model=SubjectPromptOut)
async def build_subject_prompt(
    project_id: str,
    payload: SubjectPromptIn,
    user: CurrentUser,
    session: SessionDep,
) -> SubjectPromptOut:
    """角色 / 场景 / 道具的设定图提示词。

    按项目绑定的 `sd-asset-engine` 技能模板展开（外观六要素 / 场景空间 / 道具形制），
    技能缺失或模型超时就回落到内置模板 —— 出图不能被"写提示词"这一步卡住。
    """
    await project_service.get_project(session, user.id, project_id)
    from app.domain.services import activity_log

    activity_token = activity_log.project_id_var.set(project_id)
    try:
        prompt, source, reason = await subject_prompt_service.generate(
            session,
            kind=payload.kind,
            name=payload.name,
            desc=payload.desc,
            ratio=payload.aspect_ratio,
            project_id=project_id,
        )
    finally:
        activity_log.project_id_var.reset(activity_token)
    return SubjectPromptOut(prompt=prompt, source=source, fallback_reason=reason)


@router.post("/projects/{project_id}/asset-analysis", status_code=202)
async def analyze_project_assets(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """后台执行 sd-asset-engine Step 1~3，生成角色、全部场景和关键道具三清单。"""
    await project_service.get_project(session, user.id, project_id)
    if project_id in _ASSET_ANALYZING:
        return {"started": False, "running": True, "message": "资产智能体正在拆解"}
    model = str((payload or {}).get("model") or "").strip() or None
    _ASSET_ANALYZING.add(project_id)
    _spawn(_analyze_assets(user.id, project_id, model))
    return {
        "started": True,
        "running": True,
        "message": "已启动漫剧老李三清单拆解",
        "skill": "sd-asset-engine",
    }


@router.get("/projects/{project_id}/asset-analysis-status")
async def asset_analysis_status(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    await project_service.get_project(session, user.id, project_id)
    return {"running": project_id in _ASSET_ANALYZING, "skill": "sd-asset-engine"}


@router.get("/projects/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: str, user: CurrentUser, session: SessionDep
) -> ProjectOut:
    project = await project_service.get_project(session, user.id, project_id)
    return ProjectOut.model_validate(project)
