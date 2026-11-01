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

/** 锚点 + 缩略图：有关联设定图就显示图，没有就显示锚点码 */
function SubjectChip({
  anchor,
  label,
  asset,
}: {
  anchor: string
  label: string
  asset?: { thumb_url: string | null; url: string | null }
}) {
  return (
    <span className="flex items-center gap-1.5 rounded-md border border-border-soft bg-surface px-1.5 py-1">
      {asset?.thumb_url ? (
        <img
          src={asset.thumb_url}
          alt={`${label} 设定图`}
          className="h-7 w-12 shrink-0 rounded object-cover"
        />
      ) : (
        <span className="flex h-7 w-12 shrink-0 items-center justify-center rounded border border-dashed border-border text-[8px] text-ink-faint">
          无图
        </span>
      )}
      <span className="min-w-0">
        <span className="block truncate text-[11px] text-ink">{label}</span>
        <span className="block font-mono text-[9px] text-accent">{anchor}</span>
      </span>
    </span>
  )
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

  /** 只取本段实际出现的人物和道具，避免无关参考图稀释 H3 注意力。 */
  const settingAssetIds = useMemo(() => {
    if (!plan || !seg) return []
    const ids: string[] = []
    const corpus = JSON.stringify({ shots: seg.shots, storyboard: seg.storyboard })
    for (const c of plan.subjects.characters) {
      if (!corpus.includes(c.name) && !corpus.includes(c.anchor)) continue
      const a = plan.assets[c.anchor]
      if (a?.asset_id) ids.push(a.asset_id)
    }
    const sceneAsset = plan.assets[plan.subjects.scene.anchor]
    if (sceneAsset?.asset_id) ids.push(sceneAsset.asset_id)
    for (const p of plan.subjects.props) {
      if (!corpus.includes(p.name) && !corpus.includes(p.anchor)) continue
      const a = plan.assets[p.anchor]
      if (a?.asset_id) ids.push(a.asset_id)
    }
    return [...new Set(ids)].slice(0, 9)
  }, [plan, seg])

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

          {/* 关联设定：人物 / 场景 / 道具 + 设定图 */}
          <details className="rounded-lg border border-border-soft bg-surface/30 px-2.5 py-2">
            <summary className="cursor-pointer text-[10px] font-medium text-ink-dim">
              场景资产库 · 自动供各生成段按需引用 · {plan.subjects.characters.length} 人物 / {plan.subjects.props.length} 道具
            </summary>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {plan.subjects.characters.map((c) => (
                <SubjectChip
                  key={c.anchor}
                  anchor={c.anchor}
                  label={c.name}
                  asset={plan.assets[c.anchor]}
                />
              ))}
              <SubjectChip
                anchor={plan.subjects.scene.anchor}
                label={`${plan.subjects.scene.location}${
                  plan.subjects.scene.int_ext ? `·${plan.subjects.scene.int_ext}` : ''
                }`}
                asset={plan.assets[plan.subjects.scene.anchor]}
              />
              {plan.subjects.props.map((p) => (
                <SubjectChip
                  key={p.anchor}
                  anchor={p.anchor}
                  label={p.name}
                  asset={plan.assets[p.anchor]}
                />
              ))}
            </div>
          </details>

          {/* 段选择 */}
          <div>
            <div className="mb-1.5 flex items-center gap-2 text-[10px]">
              <span className="font-medium text-ink">1. 选择生成段</span>
              <span className="text-ink-faint">一个生成段 = 一份资产引用 + 一份 H3 提示词 + 一条视频</span>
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
                  </button>
                )
              })}
            </div>
          </div>

          {seg && (
            <div className="overflow-hidden rounded-lg border border-accent/25 bg-accent/[0.035]">
              <div className="flex flex-wrap items-center gap-2 border-b border-accent/15 px-3 py-2">
                <span className="text-[11px] font-medium text-ink">当前生产单元 · 生成段 {seg.segment_no}</span>
                <span className="rounded bg-accent/10 px-1.5 py-0.5 font-mono text-[9px] text-accent">
                  {seg.target_duration_s}s
                </span>
                <span className="rounded bg-surface px-1.5 py-0.5 text-[9px] text-ink-dim">
                  {seg.shots.length} 个镜头
                </span>
                <span className="rounded bg-surface px-1.5 py-0.5 text-[9px] text-ink-dim">
                  输出 1 条视频
                </span>
                <span className="ml-auto text-[9px] text-ink-faint">剧本节拍 {seg.beat_start}–{seg.beat_end}</span>
              </div>
              <div className="px-3 py-2">
                <div className="mb-1.5 flex items-center gap-2 text-[10px]">
                  <span className="font-medium text-ink-dim">段内镜头</span>
                  <span className="text-ink-faint">只用于摄影与剪辑编排，不单独生成</span>
                </div>
                <div className="flex gap-1.5 overflow-x-auto pb-1">
                  {seg.shots.map((shot, index) => (
                    <div key={`${seg.id}-${shot.shot_no}`} className="flex shrink-0 items-stretch gap-1.5">
                      <div className="w-44 rounded border border-border-soft bg-surface/70 px-2 py-1.5">
                        <div className="flex items-center gap-1.5 text-[9px]">
                          <span className="font-medium text-accent">镜 {shot.shot_no}</span>
                          <span className="font-mono text-ink-faint">{shot.duration_s}s</span>
                          <span className="ml-auto text-ink-faint">{shot.shot_size}</span>
                        </div>
                        <p className="mt-1 line-clamp-2 text-[9.5px] leading-relaxed text-ink-dim">
                          {shot.action || shot.dialogue || shot.narrative_function}
                        </p>
                      </div>
                      {index < seg.shots.length - 1 && (
                        <span className="self-center text-[10px] text-ink-faint">→</span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 故事板图：一生成段一张多面板 CLEAN_GRID，作为视频参考图，不作为首帧。 */}
          {seg?.storyboard && (
            <div className="overflow-hidden rounded border border-border-soft bg-surface/40">
              <div className="flex flex-wrap items-center gap-2 border-b border-border-soft px-2 py-1.5 text-[10px]">
                <span className="font-medium text-ink">2. 确认本段故事板</span>
                <span className="rounded bg-accent/10 px-1.5 py-0.5 text-accent">
                  漫剧老李 · {ROUTE_LABELS[seg.storyboard_route] || '文戏拆镜'}
                </span>
                <span className="font-mono text-ink-faint">
                  段{seg.segment_no} · {seg.storyboard.panel_count}格 · {seg.storyboard.layout}
                </span>
                <span className="text-ink-faint">一张图预演整段动作，不等于逐镜出图</span>
                <button
                  className="ml-auto rounded border border-border px-1.5 py-0.5 text-ink-dim hover:border-accent/50 hover:text-accent"
                  onClick={() => setShowStoryboardPrompt((value) => !value)}
                >
                  {showStoryboardPrompt ? '收起提示词' : '查看提示词'}
                </button>
                <button
                  className="btn-primary py-1 text-[10px] disabled:opacity-50"
                  disabled={storyboardBusy || storyboardRunning}
                  onClick={() => submitStoryboard(Boolean(storyboardUrl))}
                >
                  {storyboardBusy
                    ? '提交中…'
                    : storyboardRunning
                      ? `生图中 ${storyboardTask?.progress ?? 0}%`
                      : storyboardUrl
                        ? '重新生成故事板'
                        : '生成故事板图'}
                </button>
              </div>
              {showStoryboardPrompt && (
                <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap break-words border-b border-border-soft px-2 py-1.5 font-mono text-[10px] leading-relaxed text-ink-dim">
                  {seg.storyboard.clean_grid_prompt}
                </pre>
              )}
              {(seg.p3_checklist || seg.p45_previs_prompt) && (
                <details className="border-b border-border-soft px-2 py-1.5 text-[10px] text-ink-faint">
                  <summary className="cursor-pointer text-ink-dim">
                    {seg.p3_checklist || 'P3 交付检查'} · P4.5 预演附件
                  </summary>
                  <p className="mt-1 whitespace-pre-wrap leading-relaxed">{seg.p45_previs_prompt}</p>
                </details>
              )}
              {storyboardTask?.status === 'failed' && (
                <p className="px-2 py-1.5 text-[10px] text-bad">
                  故事板生成失败：{storyboardTask.error_message ?? '未知原因'}
                </p>
              )}
              {storyboardUrl ? (
                <div className="grid gap-2 p-2 sm:grid-cols-[minmax(0,1fr)_220px]">
                  <img
                    src={storyboardUrl}
                    alt={`第${seg.segment_no}段故事板`}
                    className="max-h-72 w-full rounded bg-black/30 object-contain"
                  />
                  <div className="space-y-1.5 text-[10px] leading-relaxed text-ink-faint">
                    <p className="font-medium text-ink-dim">格子是动作相位，不是剪辑点</p>
                    {seg.storyboard.panels.map((panel, index) => (
                      <p key={panel.panel_id}>
                        <span className="font-mono text-accent">{index + 1}</span> ·{' '}
                        {panel.phase} · {panel.description}
                      </p>
                    ))}
                    <p>确认后，整张图只作视频参考，不直接当首帧。</p>
                  </div>
                </div>
              ) : (
                <div className="p-2">
                  <div className="grid gap-1.5 sm:grid-cols-2">
                    {seg.storyboard.panels.map((panel, index) => (
                      <div
                        key={panel.panel_id}
                        className="rounded border border-border-soft bg-canvas px-2 py-1.5 text-[10px]"
                      >
                        <p className="font-medium text-ink-dim">
                          格 {index + 1} · {panel.phase}
                        </p>
                        <p className="mt-0.5 line-clamp-2 text-ink-faint">{panel.description}</p>
                      </div>
                    ))}
                  </div>
                  <p className="mt-2 text-[10px] text-ink-faint">
                    文字规划已完成。生成 CLEAN_GRID 后确认人物站位和动作连续性，即可进入视频生成。
                  </p>
                </div>
              )}
            </div>
          )}
          {/* 段缝衔接（多段才有意义） */}
          {plan.segments.length > 1 && (
            <SeamPanel sceneId={sceneId} onChanged={onPlanChanged} />
          )}

          {/* 质检问题 */}
          {seg && seg.plan.issues.length > 0 && (
            <div className="space-y-1">
              {seg.plan.issues.map((i, k) => (
                <div
                  key={k}
                  className={`rounded border px-2 py-1 text-[10px] ${
                    i.severity === 'fail'
                      ? 'border-bad/40 bg-bad/10 text-bad'
                      : i.severity === 'warn'
                        ? 'border-warn/40 bg-warn/10 text-warn'
                        : 'border-border bg-surface text-ink-faint'
                  }`}
                >
                  <span className="font-mono">{i.rule}</span> {i.message}
                </div>
              ))}
            </div>
          )}

          {/* 提示词是生成段的自动产物，默认收起；七段式仅供排障。 */}
          {seg && (
            <div className="rounded border border-border-soft">
              <button
                onClick={() => {
                  const next = !showPrompt
                  setShowPrompt(next)
                  if (next && !h3Prompt) void compileH3()
                }}
                className="flex w-full items-center gap-2 px-2 py-1 text-[10px] text-ink-dim hover:text-ink"
              >
                <span className="font-medium text-ink">自动内容 · 本段 H3 提示词</span>
                <span>{h3Prompt ? `${h3Prompt.mode} 原生稿` : '生成视频时按当前参考方式自动编译'}</span>
                {h3Prompt && <span className="font-mono text-ink-faint">{h3Prompt.text.length} 字符</span>}
                <span className="ml-auto">{showPrompt ? '收起' : '展开'}</span>
              </button>
              {showPrompt && (
                <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap break-words border-t border-border-soft px-2 py-1.5 font-mono text-[10px] leading-relaxed text-ink-dim">
                  {h3Compiling
                    ? `智能体正在按漫剧老李 H3 适配规范编译，并执行 H1~H12 门禁… 已等待 ${h3CompileElapsed}s（最长 90s）`
                    : h3Prompt?.text ?? '尚未生成 H3 原生稿。'}
                </pre>
              )}
              <details className="border-t border-border-soft px-2 py-1 text-[9px] text-ink-faint">
                <summary className="cursor-pointer">查看七段式中间稿</summary>
                <pre className="mt-1 max-h-52 overflow-y-auto whitespace-pre-wrap break-words font-mono leading-relaxed">
                  {seg.plan.text}
                </pre>
              </details>
            </div>
          )}

          {/* 生成段级输入与视频生成 */}
          <div className="overflow-hidden rounded border border-border-soft bg-surface/30">
            <div className="flex flex-wrap items-center gap-2 border-b border-border-soft px-2.5 py-2 text-[10px]">
              <span className="font-medium text-ink">3. 生成当前段</span>
              <span className="text-ink-faint">段内 {seg?.shots.length ?? 0} 个镜头共用一次 H3 任务</span>
              <span className="ml-auto text-ink-dim">参考方式</span>
              <button
                onClick={() => setFeedMode('refs')}
                className={`rounded px-2 py-1 transition-colors ${
                  feedMode === 'refs'
                    ? 'bg-accent/15 font-medium text-accent'
                    : 'border border-border text-ink-dim hover:text-ink'
                }`}
              >
                统一资产 + 故事板 · 推荐
              </button>
              <button
                onClick={() => setFeedMode('frames')}
                className={`rounded px-2 py-1 transition-colors ${
                  feedMode === 'frames'
                    ? 'bg-accent/15 font-medium text-accent'
                    : 'border border-border text-ink-dim hover:text-ink'
                }`}
              >
                首尾帧控构图 · 高级
              </button>
              <span className="text-ink-faint">两种模式不能混用</span>
            </div>

            {feedMode === 'refs' ? (
              <div className="px-2.5 py-2 text-[10px] leading-relaxed text-ink-faint">
                <p>
                  系统从场景资产库中选取本段需要的人物、场景和道具；安全的整段故事板会作为动作参考。镜头不会各自重复绑定资产。
                </p>
                <p className={referenceAssetIds.length > 0 ? 'mt-1 text-ok' : 'mt-1 text-warn'}>
                  当前绑定 {referenceAssetIds.length} 张参考图
                  {storyboardAssetId
                    ? '，包含本段故事板'
                    : storyboardAssetStale
                      ? '，旧故事板与当前分镜不一致，已自动停用'
                      : storyboardAssetUnsafe
                        ? '，故事板含黑场/吞没式面板，仅用于预演，已退出 H3 参考图'
                      : '，本段故事板图尚未生成'}。
                </p>
              </div>
            ) : (
              <div className="space-y-2 px-2.5 py-2">
                <p className="text-[10px] leading-relaxed text-ink-faint">
                  用单幅段首帧或段首＋段尾帧强控构图。多面板故事板不会被当作首帧。
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <div className="rounded border border-border-soft bg-canvas p-2">
                    <div className="mb-1 flex items-center gap-2 text-[10px]">
                      <span className="font-medium text-ink">段首帧</span>
                      {isActive(firstFrameTask) && <span className="text-accent">生成中…</span>}
                      <button
                        className="ml-auto rounded border border-border px-1.5 py-0.5 text-ink-dim hover:text-accent disabled:opacity-50"
                        disabled={!seg || isActive(firstFrameTask)}
                        onClick={() => generateFrame('first', Boolean(firstFrameTask?.asset_id))}
                      >
                        {firstFrameTask?.asset_id ? '重新生成' : '智能生成'}
                      </button>
                    </div>
                    <select
                      className="field-sm w-full"
                      value={firstFrameAssetId}
                      disabled={framesLoading}
                      onChange={(event) => setFirstFrameAssetId(event.target.value)}
                    >
                      <option value="">不使用段首帧</option>
                      {frameAssets.map((asset) => (
                        <option key={asset.id} value={asset.id}>
                          {asset.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="rounded border border-border-soft bg-canvas p-2">
                    <div className="mb-1 flex items-center gap-2 text-[10px]">
                      <span className="font-medium text-ink">段尾帧</span>
                      {isActive(lastFrameTask) && <span className="text-accent">生成中…</span>}
                      <button
                        className="ml-auto rounded border border-border px-1.5 py-0.5 text-ink-dim hover:text-accent disabled:opacity-50"
                        disabled={!seg || isActive(lastFrameTask)}
                        onClick={() => generateFrame('last', Boolean(lastFrameTask?.asset_id))}
                      >
                        {lastFrameTask?.asset_id ? '重新生成' : '智能生成'}
                      </button>
                    </div>
                    <select
                      className="field-sm w-full"
                      value={lastFrameAssetId}
                      disabled={framesLoading}
                      onChange={(event) => setLastFrameAssetId(event.target.value)}
                    >
                      <option value="">不使用段尾帧</option>
                      {frameAssets.map((asset) => (
                        <option key={asset.id} value={asset.id}>
                          {asset.name}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                {!firstFrameAssetId && !lastFrameAssetId && (
                  <p className="text-[10px] text-warn">请至少生成或选择一张段首帧/段尾帧。</p>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 border-t border-border-soft px-2.5 py-2 text-[10px] text-ink-faint">
              {!videoReady && (
                <span className="rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-warn">
                  还没配 CompShare Key，提交会被拒
                </span>
              )}
              <label className="flex items-center gap-1">
                分辨率
                <select
                  className="field-sm min-w-36 py-1 text-[10px]"
                  value={resolution}
                  onChange={(event) => setResolution(event.target.value)}
                  disabled={running || busy}
                >
                  {(gen.currentVideoModel?.resolutions ?? ['480P']).map((value) => (
                    <option key={value} value={value}>
                      {RESOLUTION_LABELS[value] ?? value}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1">
                时长
                <span className="rounded border border-border px-2 py-1 font-mono text-ink-dim">
                  {duration
                    ? `${duration}s`
                    : seg?.target_duration_s
                      ? `${Math.round(seg.target_duration_s)}s · 需重拆`
                      : '未设置'}
                </span>
              </label>
              {duration > 0 && (
                <span className="rounded border border-border px-2 py-1 font-mono text-ink-dim">
                  预计 {(gen.currentVideoModel?.points_per_second?.[resolution] ?? 0) * duration} 点
                </span>
              )}
              {h3Compiling && (
                <span className="text-accent">编译 H3 原生稿并过门禁… {h3CompileElapsed}s / 90s</span>
              )}
              {running && (
                <span className="flex items-center gap-1 text-accent">
                  <span className="h-2.5 w-2.5 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
                  生成中 {task?.progress ?? 0}%
                </span>
              )}
              {task?.status === 'failed' && (
                <span className="text-bad">失败：{task.error_message ?? '未知原因'}</span>
              )}
              <button
                onClick={() => void submitVideo(Boolean(videoUrl))}
                disabled={
                  busy ||
                  running ||
                  h3Compiling ||
                  !seg ||
                  duration === 0 ||
                  (feedMode === 'frames' && !firstFrameAssetId && !lastFrameAssetId)
                }
                className="btn-primary ml-auto py-1 text-[11px] disabled:opacity-50"
              >
                {h3Compiling
                  ? `编译中 ${h3CompileElapsed}s…`
                  : busy
                    ? '提交中…'
                    : running
                      ? '生成中…'
                      : videoUrl
                        ? '重新生成视频'
                        : '生成视频'}
              </button>
            </div>
          </div>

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

          {videoUrl && (
            <video src={videoUrl} controls className="max-h-64 w-full rounded bg-black" />
          )}
        </div>
      )}
    </div>
  )
}
