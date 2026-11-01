/**
 * 场次成片区块（剧本页内嵌）。
 *
 * 一场戏 → 若干个不超过 15 秒的 H3 生成段 → 段内若干镜头：
 *   镜头只负责摄影与剪辑编排；故事板、参考资产、提示词和成片都归属于生成段。
 *
 * 默认使用故事板与人物 / 场景 / 道具做全能参考；需要精确构图或跨段衔接时，
 * 切换为单幅段首帧 / 段尾帧。两种模式由后端约束为互斥。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { api, ApiError } from '@/api/client'
import type { Asset, Scene, SceneVideoPlan, SeamReport } from '@/api/types'

import { isActive } from '@/features/generation/useGeneration'
import type { useGeneration } from '@/features/generation/useGeneration'
import SeamPanel from '@/features/director/SeamPanel'

/** H3 支持的时长档位（catalog 里 minimax-h3 的 durations） */
const DURATIONS = Array.from({ length: 12 }, (_, index) => index + 4)

const RESOLUTION_LABELS: Record<string, string> = {
  '480P': '480P · 原生 / 默认',
  '768P': '768P · 原生 / 标准',
  '1080P': '1080P · 超分',
  '2K': '2K · 超分',
  '4K': '4K · 超分',
}

const ROUTE_LABELS: Record<string, string> = {
  drama: '文戏拆镜',
  combat: '动作拆镜',
  fantasy_combat: '玄幻打戏拆镜',
}

/** 只接受与拆镜段完全一致的 H3 档位；禁止静默缩短。 */
function pickDuration(target: number): number {
  const t = Math.round(target || 0)
  return DURATIONS.includes(t) ? t : 0
}

type H3PromptResult = {
  text: string
  mode: string
  duration: number
  issues: { rule: string; severity: string; message: string }[]
  cached: boolean
}

function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    return `${error.message}${error.hint ? `\n${error.hint}` : ''}`
  }
  return error instanceof Error ? error.message : fallback
}

function frameImagePrompt(
  scene: Scene,
  seg: SceneVideoPlan['segments'][number],
  edge: 'first' | 'last',
): string {
  const source = edge === 'first' ? seg.storyboard?.entrance_frame : seg.storyboard?.exit_frame
  const details = source
    ? Object.entries(source)
        .map(([key, value]) => `${key}：${typeof value === 'string' ? value : JSON.stringify(value)}`)
        .join('；')
    : ''
  const label = edge === 'first' ? '段首帧' : '段尾帧'
  return [
    `${label}，单幅静态画面，不是分镜宫格`,
    `场景：${scene.location}，${scene.time_of_day}，${scene.int_ext}`,
    details,
    edge === 'first'
      ? '表现动作发生前的准确站位、视线、持物和构图，不提前画出动作结果'
      : '表现本段动作完成后的准确站位、视线、持物和构图，作为下一段衔接依据',
    `${seg.ratio}构图，无文字、无字幕、无水印、无边框`,
  ]
    .filter(Boolean)
    .join('。')
}

export default function SceneVideoBlock({
  projectId,
  scene,
  gen,
  onPlanChanged,
}: {
  projectId: string
  scene: Scene
  gen: ReturnType<typeof useGeneration>
  /** 拆镜 / 编译完成后通知外层刷新分镜数据 */
  onPlanChanged?: () => void
}) {
  const sceneId = scene.id
  const [open, setOpen] = useState(false)
  const [plan, setPlan] = useState<SceneVideoPlan | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showPrompt, setShowPrompt] = useState(false)
  const [showStoryboardPrompt, setShowStoryboardPrompt] = useState(false)
  const [segIdx, setSegIdx] = useState(0)
  const [duration, setDuration] = useState(0)
  const [resolution, setResolution] = useState('480P')
  const [renderUrls, setRenderUrls] = useState<Record<string, string>>({})
  const [frameAssets, setFrameAssets] = useState<Asset[]>([])
  const [framesLoading, setFramesLoading] = useState(false)
  const [firstFrameAssetId, setFirstFrameAssetId] = useState('')
  const [lastFrameAssetId, setLastFrameAssetId] = useState('')
  const [h3Prompt, setH3Prompt] = useState<H3PromptResult | null>(null)
  const [h3Compiling, setH3Compiling] = useState(false)
  const [h3CompileElapsed, setH3CompileElapsed] = useState(0)
  const h3CompilingRef = useRef(false)
  /**
   * 喂图模式 —— 后端硬约束：首尾帧与参考素材不能混用，必须二选一。
   * refs   = 人物/场景/道具 + 安全的故事板，锁定角色和空间一致性（默认）
   * frames = 段首/段尾的单幅画面，强控制构图和衔接（高级）
   */
  const [feedMode, setFeedMode] = useState<'refs' | 'frames'>('refs')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const d = await api.post<SceneVideoPlan>(`/scenes/${sceneId}/video-plan`)
      setPlan(d)
      setSegIdx((i) => Math.min(i, Math.max(0, d.segments.length - 1)))
    } catch (e) {
      setError(errorText(e, '方案加载失败'))
    } finally {
      setLoading(false)
    }
  }, [sceneId])

  // 收起时不拉 —— 一页几十个场次，全拉会把剧本页拖慢
  useEffect(() => {
    if (open) void load()
  }, [open, load])

  const seg = plan?.segments[segIdx] ?? null

  const firstFrameTask = seg
    ? gen.tasks.find(
        (item) => item.kind === 'image' && item.target_kind === 'segment_first_frame' && item.target_id === seg.id,
      )
    : undefined
  const lastFrameTask = seg
    ? gen.tasks.find(
        (item) => item.kind === 'image' && item.target_kind === 'segment_last_frame' && item.target_id === seg.id,
      )
    : undefined

  // 时长默认跟段目标走
  useEffect(() => {
    if (seg) setDuration(pickDuration(seg.target_duration_s))
  }, [seg?.id, seg?.target_duration_s])

  // 分辨率属于生成段参数。切段时恢复该段上次选择；切模型时回退到该模型支持的档位。
  useEffect(() => {
    const supported = gen.currentVideoModel?.resolutions ?? ['480P']
    const saved = seg?.resolution || '480P'
    setResolution(
      supported.includes(saved)
        ? saved
        : supported.includes('480P')
          ? '480P'
          : supported[0] || '480P',
    )
  }, [gen.currentVideoModel?.model, seg?.id, seg?.resolution])

  // 已生成但不在最近任务列表里的段成片，单独取签名地址
  useEffect(() => {
    if (!plan) return
    for (const sg of plan.segments) {
      if (!sg.render_asset_id || renderUrls[sg.id]) continue
      void api
        .get<Asset>(`/assets/${sg.render_asset_id}`)
        .then((a) => setRenderUrls((prev) => ({ ...prev, [sg.id]: a.url ?? '' })))
        .catch(() => undefined)
    }
  }, [plan, renderUrls])

  const task = seg
    ? gen.tasks.find((item) => item.kind === 'video' && item.target_kind === 'segment' && item.target_id === seg.id)
    : undefined
  const storyboardTask = seg
    ? gen.tasks.find((item) => item.kind === 'image' && item.target_kind === 'storyboard' && item.target_id === seg.id)
    : undefined
  const running = isActive(task)
  const storyboardRunning = isActive(storyboardTask)
  const busy = seg ? gen.busy[`vid-${seg.id}`] : false
  const storyboardBusy = seg ? gen.busy[`stb-${seg.id}`] : false
  const videoReady = gen.configured.compshare === true
  const videoUrl = task?.asset_url ?? (seg ? renderUrls[seg.id] : undefined) ?? undefined

  const savedStoryboardAsset = seg?.storyboard?.asset
  const storyboardAssetStale = Boolean(savedStoryboardAsset?.stale && !storyboardTask?.asset_id)
  const storyboardAssetUnsafe = Boolean(
    savedStoryboardAsset && !savedStoryboardAsset.stale && savedStoryboardAsset.video_safe === false,
  )
  const taskStoryboardAssetId = storyboardTask?.asset_id ?? null
  const taskStoryboardKnownUnsafe = Boolean(
    storyboardAssetUnsafe && taskStoryboardAssetId === savedStoryboardAsset?.asset_id,
  )
  const storyboardAssetId =
    (!taskStoryboardKnownUnsafe ? taskStoryboardAssetId : null) ??
    (!savedStoryboardAsset?.stale && savedStoryboardAsset?.video_safe !== false
      ? savedStoryboardAsset?.asset_id
      : null) ??
    null
  const storyboardUrl =
    storyboardTask?.asset_url ??
    storyboardTask?.thumb_url ??
    seg?.storyboard?.asset?.url ??
    seg?.storyboard?.asset?.thumb_url ??
    null

  /** 只取本段实际出现的人物和道具，供工作台展示并避免无关参考图稀释 H3 注意力。 */
  const segmentSettingAssets = useMemo(() => {
    if (!plan || !seg) return []
    const items: {
      anchor: string
      label: string
      kind: '人物' | '场景' | '道具'
      asset_id: string
      url: string | null
      thumb_url: string | null
    }[] = []
    const corpus = JSON.stringify({ shots: seg.shots, storyboard: seg.storyboard })
    for (const c of plan.subjects.characters) {
      if (!corpus.includes(c.name) && !corpus.includes(c.anchor)) continue
      const a = plan.assets[c.anchor]
      if (a?.asset_id) items.push({ ...a, anchor: c.anchor, label: c.name, kind: '人物' })
    }
    const sceneAsset = plan.assets[plan.subjects.scene.anchor]
    if (sceneAsset?.asset_id) {
      items.push({
        ...sceneAsset,
        anchor: plan.subjects.scene.anchor,
        label: plan.subjects.scene.location,
        kind: '场景',
      })
    }
    for (const p of plan.subjects.props) {
      if (!corpus.includes(p.name) && !corpus.includes(p.anchor)) continue
      const a = plan.assets[p.anchor]
      if (a?.asset_id) items.push({ ...a, anchor: p.anchor, label: p.name, kind: '道具' })
    }
    return items.filter((item, index) => items.findIndex((other) => other.asset_id === item.asset_id) === index).slice(0, 9)
  }, [plan, seg])

  const settingAssetIds = useMemo(
    () => segmentSettingAssets.map((item) => item.asset_id),
    [segmentSettingAssets],
  )

  /** 视频参考图：本段故事板优先，再补角色、场景、道具；H3 总计最多 9 张图。 */
  const referenceAssetIds = useMemo(
    () => [...new Set([...(storyboardAssetId ? [storyboardAssetId] : []), ...settingAssetIds])].slice(0, 9),
    [storyboardAssetId, settingAssetIds],
  )

  useEffect(() => {
    setH3Prompt(null)
  }, [seg?.id, feedMode, firstFrameAssetId, lastFrameAssetId, referenceAssetIds, gen.llmModel])

  useEffect(() => {
    if (!h3Compiling) {
      setH3CompileElapsed(0)
      return
    }
    const startedAt = Date.now()
    const tick = () => setH3CompileElapsed(Math.floor((Date.now() - startedAt) / 1000))
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  }, [h3Compiling])

  const loadFrameAssets = useCallback(async () => {
    if (!seg || feedMode !== 'frames') return
    setFramesLoading(true)
    try {
      const [assetsResult, seamReport] = await Promise.all([
        api.get<{ items: Asset[] }>(`/projects/${projectId}/assets?kind=image&limit=200`),
        api.get<SeamReport>(`/scenes/${sceneId}/seam-report`).catch(() => null),
      ])
      setFrameAssets(
        assetsResult.items.filter(
          (asset) =>
            asset.role === 'keyframe' ||
            ['segment_first_frame', 'segment_last_frame', 'seam', 'shot'].includes(
              asset.target_kind ?? '',
            ),
        ),
      )
      const previousSeam = seamReport?.seams.find(
        (item) => item.next_segment_no === seg.segment_no && item.seam_ready,
      )
      setFirstFrameAssetId(firstFrameTask?.asset_id ?? previousSeam?.seam_asset_id ?? '')
      setLastFrameAssetId(lastFrameTask?.asset_id ?? '')
    } catch (loadError) {
      setError(errorText(loadError, '首尾帧素材加载失败'))
    } finally {
      setFramesLoading(false)
    }
  }, [feedMode, firstFrameTask?.asset_id, lastFrameTask?.asset_id, projectId, sceneId, seg])

  useEffect(() => {
    void loadFrameAssets()
  }, [loadFrameAssets])

  const generateFrame = (edge: 'first' | 'last', force = false) => {
    if (!seg) return
    void gen.submit(
      {
        prompt: frameImagePrompt(scene, seg, edge),
        targetKind: edge === 'first' ? 'segment_first_frame' : 'segment_last_frame',
        targetId: seg.id,
        aspectRatio: seg.ratio || '9:16',
        referenceAssetIds: settingAssetIds.slice(0, 8),
        force,
      },
      `${edge === 'first' ? 'first' : 'last'}-frame-${seg.id}`,
    )
  }

  /**
   * 最终提交参数 —— 首尾帧与参考素材二选一（后端 422 约束）。
   * refs 模式：人物/场景/道具和故事板作为参考图，默认锁一致性。
   * frames 模式：只传单幅段首/段尾帧，不混入参考素材。
   */
  const feedArgs = useMemo(() => {
    if (feedMode === 'frames') {
      return {
        firstFrameAssetId: firstFrameAssetId || undefined,
        lastFrameAssetId: lastFrameAssetId || undefined,
        referenceAssetIds: [] as string[],
      }
    }
    return {
      firstFrameAssetId: undefined,
      lastFrameAssetId: undefined,
      referenceAssetIds: referenceAssetIds.slice(0, 9),
    }
  }, [feedMode, firstFrameAssetId, lastFrameAssetId, referenceAssetIds])

  const compileH3 = async (): Promise<H3PromptResult | null> => {
    if (!seg || duration === 0 || h3CompilingRef.current) return null
    h3CompilingRef.current = true
    setH3Compiling(true)
    setError(null)
    try {
      const result = await api.post<H3PromptResult>(`/segments/${seg.id}/h3-prompt`, {
        first_frame_asset_id: feedArgs.firstFrameAssetId,
        last_frame_asset_id: feedArgs.lastFrameAssetId,
        reference_asset_ids: feedArgs.referenceAssetIds,
        model: gen.llmModel,
      })
      setH3Prompt(result)
      return result
    } catch (compileError) {
      setError(errorText(compileError, 'H3 原生提示词编译失败'))
      return null
    } finally {
      h3CompilingRef.current = false
      setH3Compiling(false)
    }
  }

  const submitVideo = async (force = false) => {
    if (!plan || !seg || duration === 0) return
    const compiled = h3Prompt ?? (await compileH3())
    if (!compiled) return
    await gen.submitVideo(
      {
        prompt: compiled.text,
        segmentId: seg.id,
        resolution,
        duration,
        ratio: seg.ratio || '9:16',
        firstFrameAssetId: feedArgs.firstFrameAssetId,
        lastFrameAssetId: feedArgs.lastFrameAssetId,
        referenceAssetIds: feedArgs.referenceAssetIds,
        force,
      },
      `vid-${seg.id}`,
    )
  }

  const submitStoryboard = (force = false) => {
    if (!seg?.storyboard?.clean_grid_prompt) return
    void gen.submit(
      {
        prompt: seg.storyboard.clean_grid_prompt,
        targetKind: 'storyboard',
        targetId: seg.id,
        aspectRatio: '16:9',
        referenceAssetIds: settingAssetIds.slice(0, 8),
        force,
      },
      `stb-${seg.id}`,
    )
  }

  const autoStoryboard = async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await api.post<{ agent_session_id?: string }>(`/scenes/${sceneId}/auto-storyboard`, {
        force: Boolean(plan?.segments.length),
      })
      if (result.agent_session_id) {
        window.dispatchEvent(
          new CustomEvent('aidrama:agent-session-created', {
            detail: { sessionId: result.agent_session_id },
          }),
        )
      }
      setOpen(true)
      await load()
      onPlanChanged?.()
    } catch (e) {
      setError(errorText(e, '生成分镜失败'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-border-soft bg-canvas">
      {/* 头部 */}
      <div className="flex flex-wrap items-center gap-2 border-b border-border-soft px-2.5 py-1.5">
        <button
          onClick={() => setOpen((v) => !v)}
          className="flex items-center gap-1.5 text-[11px] font-medium text-ink hover:text-accent"
        >
          <span className="text-[9px] text-ink-faint">{open ? '▼' : '▶'}</span>
          场景视频生产
        </button>
        {plan && plan.segments.length > 0 && (
          <span className="font-mono text-[10px] text-ink-faint">
            {plan.segments.length} 个生成段 · {plan.segments.reduce((sum, item) => sum + item.shots.length, 0)} 镜头 · 输出 {plan.segments.length} 条视频
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {open && (
            <>
              <button
                onClick={() => void autoStoryboard()}
                disabled={loading}
                className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50"
                title="调用智能体读取漫剧老李技能，生成镜头、H3 视频段和故事板规划"
              >
                {loading ? '生成分镜中…' : plan?.segments.length ? '重新生成分镜' : '生成分镜'}
              </button>
              <button
                onClick={() => void load()}
                disabled={loading}
                className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50"
                title="按当前镜头重新整理生成段方案，不会重做镜头"
              >
                刷新段方案
              </button>
            </>
          )}
        </div>
      </div>

      {error && (
        <div
          className="fixed inset-0 z-[120] flex items-center justify-center bg-black/65 p-4 backdrop-blur-[2px]"
          onClick={() => setError(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby={`scene-video-error-${sceneId}`}
            className="w-full max-w-md rounded-xl border border-bad/45 bg-surface p-4 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start gap-3">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-bad/15 text-lg text-bad">
                !
              </span>
              <div className="min-w-0 flex-1">
                <h3 id={`scene-video-error-${sceneId}`} className="text-sm font-semibold text-ink">
                  操作未完成
                </h3>
                <p className="mt-2 whitespace-pre-line text-[12px] leading-relaxed text-ink-dim">
                  {error}
                </p>
              </div>
            </div>
            <div className="mt-4 flex justify-end">
              <button className="btn-primary px-4 py-1.5 text-[12px]" onClick={() => setError(null)}>
                知道了
              </button>
            </div>
          </div>
        </div>
      )}

      {!open ? null : !plan ? (
        <div className="p-2.5 text-[11px] text-ink-faint">{loading ? '成片方案加载中…' : ''}</div>
      ) : plan.segments.length === 0 ? (
        <div className="flex flex-wrap items-center gap-2 p-2.5">
          <span className="text-[11px] text-ink-dim">
            这一场还没拆镜 —— 点「生成分镜」，由智能体读取漫剧老李技能并生成镜头、H3 生成段和 CLEAN_GRID 故事板提示词。
          </span>
          <button
            onClick={() => void autoStoryboard()}
            disabled={loading}
            className="btn-primary ml-auto py-1 text-[11px] disabled:opacity-50"
          >
            {loading ? '生成分镜中…' : '生成分镜'}
          </button>
        </div>
      ) : (
        <div className="space-y-3 p-2.5">
          <div className="rounded-lg border border-accent/20 bg-accent/[0.055] px-3 py-2.5">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
              <span className="font-medium text-accent">结构</span>
              <span className="text-ink-dim">1 个场景</span>
              <span className="text-ink-faint">→</span>
              <span className="text-ink-dim">{plan.segments.length} 个生成段（每段一次视频任务）</span>
              <span className="text-ink-faint">→</span>
              <span className="text-ink-dim">每段包含若干镜头</span>
            </div>
            <p className="mt-1 text-[10px] leading-relaxed text-ink-faint">
              镜头只描述机位、动作和剪辑顺序，不单独配资产、写提示词或生成视频。资产、故事板、H3 提示词和成片统一归到生成段。
            </p>
          </div>

          {/* 段选择 */}
          <div>
            <div className="mb-1.5 flex items-center gap-2 text-[10px]">
              <span className="font-medium text-ink">1. 生成段与镜头</span>
              <span className="text-ink-faint">镜头直接列出；点击生成段进入对应生产工作台</span>
            </div>
            <div className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
              {plan.segments.map((sg, i) => {
                const hasStoryboard = Boolean(
                  gen.tasks.find(
                    (item) =>
                      item.kind === 'image' &&
                      item.target_kind === 'storyboard' &&
                      item.target_id === sg.id &&
                      item.status === 'succeeded',
                  ) ?? sg.storyboard?.asset,
                )
                const hasVideo = Boolean(
                  gen.tasks.find(
                    (item) =>
                      item.kind === 'video' &&
                      item.target_kind === 'segment' &&
                      item.target_id === sg.id &&
                      item.status === 'succeeded',
                  ) ?? sg.render_asset_id,
                )
                return (
                  <button
                    key={sg.id}
                    onClick={() => setSegIdx(i)}
                    className={`rounded-lg border px-2.5 py-2 text-left transition-colors ${
                      i === segIdx
                        ? 'border-accent/50 bg-accent/10'
                        : 'border-border-soft bg-surface/40 hover:border-accent/30'
                    }`}
                  >
                    <span className="flex items-center gap-2 text-[11px]">
                      <span
                        className={
                          i === segIdx ? 'font-medium text-accent' : 'font-medium text-ink'
                        }
                      >
                        生成段 {sg.segment_no}
                      </span>
                      <span className="font-mono text-ink-faint">{sg.target_duration_s}s · {sg.shots.length} 镜</span>
                      <span className="ml-auto text-[9px] text-ink-faint">
                        1 次视频
                      </span>
                    </span>
                    <span className="mt-1 flex gap-2 text-[9.5px]">
                      <span className={hasStoryboard ? 'text-ok' : 'text-ink-faint'}>
                        {hasStoryboard ? '● 故事板已完成' : '○ 待生成故事板'}
                      </span>
                      <span className={hasVideo ? 'text-ok' : 'text-ink-faint'}>
                        {hasVideo ? '● 视频已完成' : '○ 待生成视频'}
                      </span>
                    </span>
                    <span className="mt-2 block space-y-1 border-t border-border-soft/70 pt-1.5">
                      {sg.shots.map((shot) => (
                        <span
                          key={`${sg.id}-overview-${shot.shot_no}`}
                          className="flex min-w-0 items-center gap-1.5 text-[9px] text-ink-faint"
                        >
                          <span className="shrink-0 font-medium text-accent">镜 {shot.shot_no}</span>
                          <span className="shrink-0 font-mono">{shot.duration_s}s</span>
                          <span className="truncate text-ink-dim">
                            {shot.action || shot.dialogue || shot.narrative_function}
                          </span>
                        </span>
                      ))}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>

          {seg && (
            <>
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-accent/25 bg-accent/[0.04] px-3 py-2">
                  <span className="text-[11px] font-medium text-ink">当前生成段 {seg.segment_no}</span>
                  <span className="rounded bg-accent/10 px-1.5 py-0.5 font-mono text-[9px] text-accent">{seg.target_duration_s}s</span>
                  <span className="rounded bg-surface px-1.5 py-0.5 text-[9px] text-ink-dim">{seg.shots.length} 镜头</span>
                  <span className="rounded bg-surface px-1.5 py-0.5 text-[9px] text-ink-dim">输出 1 条视频</span>
                  <span className="ml-auto text-[9px] text-ink-faint">剧本节拍 {seg.beat_start}–{seg.beat_end}</span>
                </div>

                <div className="grid items-start gap-2 lg:grid-cols-2 xl:grid-cols-[minmax(230px,0.85fr)_minmax(300px,1.15fr)_minmax(270px,0.95fr)]">
                  <section className="min-w-0 rounded-lg border border-border-soft bg-surface/35 p-2.5">
                    <div className="mb-2 flex flex-wrap items-center gap-1.5">
                      <span className="text-[10px] font-medium text-ink">故事板图</span>
                      <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] text-accent">
                        漫剧老李 · {ROUTE_LABELS[seg.storyboard_route] || '文戏拆镜'}
                      </span>
                      {seg.storyboard && <span className="font-mono text-[9px] text-ink-faint">{seg.storyboard.panel_count} 格</span>}
                    </div>

                    {seg.storyboard ? (
                      <>
                        <div className="relative flex min-h-56 items-center justify-center overflow-hidden rounded-md border border-border-soft bg-black/25">
                          {storyboardUrl ? (
                            <img src={storyboardUrl} alt={`第${seg.segment_no}段故事板`} className="max-h-[420px] w-full object-contain" />
                          ) : (
                            <div className="grid w-full grid-cols-2 gap-1.5 p-2">
                              {seg.storyboard.panels.map((panel, index) => (
                                <div key={panel.panel_id} className="min-h-24 rounded border border-border-soft bg-surface/70 p-2 text-[9px]">
                                  <p className="font-medium text-accent">格 {index + 1} · {panel.phase}</p>
                                  <p className="mt-1 line-clamp-4 leading-relaxed text-ink-dim">{panel.description}</p>
                                </div>
                              ))}
                            </div>
                          )}
                          {(storyboardBusy || storyboardRunning) && (
                            <div className="absolute inset-0 flex items-center justify-center bg-black/65 text-[10px] text-white">
                              {storyboardBusy ? '提交中…' : `故事板生成中 ${storyboardTask?.progress ?? 0}%`}
                            </div>
                          )}
                        </div>
                        <p className="mt-1.5 text-[9px] leading-relaxed text-ink-faint">一张图预演整段动作相位，不等于逐镜出图，也不会直接当首帧。</p>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          <button className="btn-primary py-1 text-[10px] disabled:opacity-50" disabled={storyboardBusy || storyboardRunning} onClick={() => submitStoryboard(Boolean(storyboardUrl))}>
                            {storyboardUrl ? '重新生成故事板' : '生成故事板图'}
                          </button>
                          <button className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent" onClick={() => setShowStoryboardPrompt((value) => !value)}>
                            {showStoryboardPrompt ? '收起出图提示词' : '查看出图提示词'}
                          </button>
                        </div>
                        {showStoryboardPrompt && (
                          <pre className="mt-2 max-h-52 overflow-y-auto whitespace-pre-wrap break-words rounded border border-border-soft bg-canvas p-2 font-mono text-[9px] leading-relaxed text-ink-dim">{seg.storyboard.clean_grid_prompt}</pre>
                        )}
                        {(seg.p3_checklist || seg.p45_previs_prompt) && (
                          <details className="mt-2 rounded border border-border-soft px-2 py-1.5 text-[9px] text-ink-faint">
                            <summary className="cursor-pointer text-ink-dim">预演检查附件</summary>
                            <p className="mt-1 whitespace-pre-wrap leading-relaxed">{seg.p3_checklist}{'\n'}{seg.p45_previs_prompt}</p>
                          </details>
                        )}
                        {storyboardTask?.status === 'failed' && <p className="mt-2 text-[9px] text-bad">故事板生成失败：{storyboardTask.error_message ?? '未知原因'}</p>}
                      </>
                    ) : (
                      <div className="flex min-h-56 items-center justify-center rounded border border-dashed border-border text-[10px] text-ink-faint">本段还没有故事板规划</div>
                    )}
                  </section>

                  <section className="min-w-0 rounded-lg border border-border-soft bg-surface/35 p-2.5">
                    <div className="mb-2 flex items-center gap-2">
                      <span className="text-[10px] font-medium text-ink">分镜提示词</span>
                      <span className="text-[9px] text-ink-faint">{seg.shots.length} 镜 · 按顺序合并成一份 H3 提示词</span>
                    </div>
                    <div className="space-y-1.5">
                      {seg.shots.map((shot) => (
                        <article key={`${seg.id}-${shot.shot_no}`} className="rounded-md border border-border-soft bg-surface/55 p-2">
                          <div className="flex flex-wrap items-center gap-1.5 text-[9px]">
                            <span className="font-medium text-accent">镜 {shot.shot_no}</span>
                            <span className="rounded bg-canvas px-1 py-0.5 font-mono text-ink-dim">{shot.duration_s}s</span>
                            <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.shot_size}</span>
                            <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.camera_view}</span>
                            <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.camera_move}</span>
                          </div>
                          {shot.narrative_function && <p className="mt-1 text-[9px] text-ink-faint">职责：{shot.narrative_function}</p>}
                          {shot.action && <p className="mt-1 text-[10px] leading-relaxed text-ink-dim">{shot.action}</p>}
                          {shot.dialogue && <p className="mt-1 border-l-2 border-accent/45 pl-2 text-[10px] leading-relaxed text-ink">{shot.dialogue}</p>}
                          {(shot.state_before || shot.state_after) && <p className="mt-1 text-[9px] text-ink-faint">{shot.state_before || '起始状态'} → {shot.state_after || '结束状态'}</p>}
                        </article>
                      ))}
                    </div>

                    <div className="mt-2 rounded border border-border-soft bg-canvas">
                      <button
                        onClick={() => {
                          const next = !showPrompt
                          setShowPrompt(next)
                          if (next && !h3Prompt) void compileH3()
                        }}
                        className="flex w-full items-center gap-2 px-2 py-1.5 text-[9px] text-ink-dim hover:text-ink"
                      >
                        <span className="font-medium">自动合并的 H3 段提示词</span>
                        {h3Prompt && <span className="font-mono text-ink-faint">{h3Prompt.text.length} 字符</span>}
                        <span className="ml-auto">{showPrompt ? '收起' : '查看'}</span>
                      </button>
                      {showPrompt && (
                        <pre className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words border-t border-border-soft p-2 font-mono text-[9px] leading-relaxed text-ink-dim">
                          {h3Compiling ? `智能体正在按漫剧老李 H3 规范编译并执行 H1~H12 门禁… ${h3CompileElapsed}s / 90s` : h3Prompt?.text ?? '尚未生成 H3 原生稿。'}
                        </pre>
                      )}
                      <details className="border-t border-border-soft px-2 py-1 text-[9px] text-ink-faint">
                        <summary className="cursor-pointer">查看七段式中间稿</summary>
                        <pre className="mt-1 max-h-44 overflow-y-auto whitespace-pre-wrap break-words font-mono leading-relaxed">{seg.plan.text}</pre>
                      </details>
                    </div>
                  </section>

                  <section className="min-w-0 rounded-lg border border-border-soft bg-surface/35 p-2.5 lg:col-span-2 xl:col-span-1">
                    <div>
                      <div className="mb-2 flex items-center gap-2">
                        <span className="text-[10px] font-medium text-ink">关联资产</span>
                        <span className="text-[9px] text-ink-faint">本段使用 {segmentSettingAssets.length} 张设定图{storyboardAssetId ? ' + 故事板' : ''}</span>
                      </div>
                      {segmentSettingAssets.length > 0 ? (
                        <div className="grid grid-cols-3 gap-1.5">
                          {segmentSettingAssets.map((asset) => (
                            <div key={asset.asset_id} className="overflow-hidden rounded border border-border-soft bg-surface/60" title={`${asset.kind} · ${asset.label} · ${asset.anchor}`}>
                              {asset.thumb_url || asset.url ? (
                                <img src={asset.thumb_url || asset.url || ''} alt={asset.label} className="aspect-[4/3] w-full object-cover" />
                              ) : (
                                <div className="flex aspect-[4/3] items-center justify-center text-[9px] text-ink-faint">无图</div>
                              )}
                              <div className="px-1.5 py-1">
                                <p className="truncate text-[9px] text-ink">{asset.label}</p>
                                <p className="text-[8px] text-ink-faint">{asset.kind}</p>
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="rounded border border-dashed border-warn/40 bg-warn/5 px-2 py-3 text-center text-[9px] text-warn">本段还没有可用的角色 / 场景 / 道具设定图</div>
                      )}
                    </div>

                    <div className="mt-3 overflow-hidden rounded-md border border-border-soft bg-canvas">
                      <div className="border-b border-border-soft px-2 py-1.5">
                        <div className="flex items-center gap-2">
                          <span className="text-[10px] font-medium text-ink">生成视频</span>
                          <span className="text-[9px] text-ink-faint">本段一次 H3 任务</span>
                          {running && <span className="ml-auto text-[9px] text-accent">生成中 {task?.progress ?? 0}%</span>}
                        </div>
                        <div className="mt-1.5 grid grid-cols-2 gap-1">
                          <button onClick={() => setFeedMode('refs')} className={`rounded px-1.5 py-1 text-[9px] transition-colors ${feedMode === 'refs' ? 'bg-accent/15 font-medium text-accent' : 'border border-border text-ink-dim hover:text-ink'}`}>统一资产 + 故事板</button>
                          <button onClick={() => setFeedMode('frames')} className={`rounded px-1.5 py-1 text-[9px] transition-colors ${feedMode === 'frames' ? 'bg-accent/15 font-medium text-accent' : 'border border-border text-ink-dim hover:text-ink'}`}>首尾帧控构图</button>
                        </div>
                      </div>

                      {feedMode === 'refs' ? (
                        <div className="border-b border-border-soft px-2 py-1.5 text-[9px] leading-relaxed text-ink-faint">
                          当前绑定 {referenceAssetIds.length} 张参考图。
                          {storyboardAssetId ? ' 已包含本段故事板。' : storyboardAssetStale ? ' 旧故事板已过期并停用。' : storyboardAssetUnsafe ? ' 故事板未通过视频安全检查，仅作预演。' : ' 故事板图尚未生成。'}
                        </div>
                      ) : (
                        <div className="space-y-1.5 border-b border-border-soft p-2">
                          <div className="flex items-center gap-1.5">
                            <select className="field-sm min-w-0 flex-1 text-[9px]" value={firstFrameAssetId} disabled={framesLoading} onChange={(event) => setFirstFrameAssetId(event.target.value)}>
                              <option value="">选择段首帧</option>
                              {frameAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                            </select>
                            <button className="rounded border border-border px-1.5 py-1 text-[9px] text-ink-dim hover:text-accent disabled:opacity-50" disabled={!seg || isActive(firstFrameTask)} onClick={() => generateFrame('first', Boolean(firstFrameTask?.asset_id))}>{firstFrameTask?.asset_id ? '重出首帧' : '生成首帧'}</button>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <select className="field-sm min-w-0 flex-1 text-[9px]" value={lastFrameAssetId} disabled={framesLoading} onChange={(event) => setLastFrameAssetId(event.target.value)}>
                              <option value="">选择段尾帧</option>
                              {frameAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                            </select>
                            <button className="rounded border border-border px-1.5 py-1 text-[9px] text-ink-dim hover:text-accent disabled:opacity-50" disabled={!seg || isActive(lastFrameTask)} onClick={() => generateFrame('last', Boolean(lastFrameTask?.asset_id))}>{lastFrameTask?.asset_id ? '重出尾帧' : '生成尾帧'}</button>
                          </div>
                        </div>
                      )}

                      <div className="flex aspect-video items-center justify-center bg-black/35 p-2">
                        {videoUrl ? (
                          <video src={videoUrl} controls className="h-full w-full rounded bg-black object-contain" />
                        ) : running ? (
                          <div className="text-center text-[10px] text-accent"><span className="mx-auto mb-2 block h-5 w-5 animate-spin rounded-full border-2 border-accent border-t-transparent" />正在生成本段视频… {task?.progress ?? 0}%</div>
                        ) : (
                          <div className="text-center text-[9px] leading-relaxed text-ink-faint"><p>本段视频还未生成</p><p className="mt-1">将按左侧故事板和中间镜头顺序生成</p></div>
                        )}
                      </div>

                      <div className="space-y-2 border-t border-border-soft p-2 text-[9px] text-ink-faint">
                        {!videoReady && <p className="rounded border border-warn/40 bg-warn/10 px-1.5 py-1 text-warn">还没配 CompShare Key，提交会被拒</p>}
                        <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-1.5">
                          <select className="field-sm min-w-0 py-1 text-[9px]" value={resolution} onChange={(event) => setResolution(event.target.value)} disabled={running || busy}>
                            {(gen.currentVideoModel?.resolutions ?? ['480P']).map((value) => <option key={value} value={value}>{RESOLUTION_LABELS[value] ?? value}</option>)}
                          </select>
                          <span className="rounded border border-border px-2 py-1 font-mono text-ink-dim">{duration ? `${duration}s` : '时长需重拆'}</span>
                        </div>
                        <div className="flex items-center gap-2">
                          {duration > 0 && <span>预计 {(gen.currentVideoModel?.points_per_second?.[resolution] ?? 0) * duration} 点</span>}
                          {h3Compiling && <span className="text-accent">编译提示词 {h3CompileElapsed}s / 90s</span>}
                          {task?.status === 'failed' && <span className="truncate text-bad" title={task.error_message ?? ''}>失败：{task.error_message ?? '未知原因'}</span>}
                        </div>
                        <button
                          onClick={() => void submitVideo(Boolean(videoUrl))}
                          disabled={busy || running || h3Compiling || duration === 0 || (feedMode === 'frames' && !firstFrameAssetId && !lastFrameAssetId)}
                          className="btn-primary w-full py-1.5 text-[10px] disabled:opacity-50"
                        >
                          {h3Compiling ? `编译中 ${h3CompileElapsed}s…` : busy ? '提交中…' : running ? '生成中…' : videoUrl ? '重新生成本段视频' : '生成本段视频'}
                        </button>
                      </div>
                    </div>
                  </section>
                </div>
              </div>

              {plan.segments.length > 1 && <SeamPanel sceneId={sceneId} onChanged={onPlanChanged} />}

              {seg.plan.issues.length > 0 && (
                <div className="space-y-1">
                  {seg.plan.issues.map((issue, index) => (
                    <div key={`${issue.rule}-${index}`} className={`rounded border px-2 py-1 text-[10px] ${issue.severity === 'fail' ? 'border-bad/40 bg-bad/10 text-bad' : issue.severity === 'warn' ? 'border-warn/40 bg-warn/10 text-warn' : 'border-border bg-surface text-ink-faint'}`}>
                      <span className="font-mono">{issue.rule}</span> {issue.message}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {seg && duration === 0 && (
            <p className="text-[10px] text-warn">
              旧分镜段目标为 {seg.target_duration_s}s，不属于 H3 的 {DURATIONS.join('/')} 秒档位。请点击“重新智能拆镜”，系统不会再静默改时长。
            </p>
          )}

          {gen.error && (
            <p className="rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">
              {gen.error}
            </p>
          )}

        </div>
      )}
    </div>
  )
}
