/** 单个 H3 生成段的独立生产工作台。场景中的多个工作台按顺序直接展开。 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { api, ApiError } from '@/api/client'
import type { Asset, Scene, SceneVideoPlan, SeamReport } from '@/api/types'
import { generationStatusLabel, isActive } from '@/features/generation/useGeneration'
import type { useGeneration } from '@/features/generation/useGeneration'
import { subjectId } from '@/features/director/subjectImages'
import CameraDirectorConsole from '@/features/director/CameraDirectorConsole'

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

function pickDuration(target: number): number {
  const value = Math.round(target || 0)
  return DURATIONS.includes(value) ? value : 0
}

type H3PromptResult = {
  text: string
  mode: string
  duration: number
  issues: { rule: string; severity: string; message: string }[]
  shot_linkage: ShotLinkage[]
  cached: boolean
  continuity?: {
    previous_segment_no: number | null
    used_previous_exit: boolean
    entrance_mismatches_repaired: string[]
    continuity_picture_bound: boolean
    continuity_video_bound: boolean
    voice_references_bound: number
  }
}

type ShotLinkage = {
  from_shot: number
  to_shot: number
  cut_at_seconds: number
  from_state: string
  to_state: string
  status: 'ok' | 'warn'
  issues: { dimension: string; severity: string; message: string }[]
  checks: string[]
}

type CutPreview = {
  fromShot: number
  toShot: number
  cutAt: number
  before: string
  after: string
}

type ContinuityReference = {
  assetId: string
  thumbUrl: string | null
  previousSegmentNo: number
}

type DialogueAudioResult = {
  items: {
    asset_id: string
    character_name: string
    mode: 'synthesized' | 'reference'
    cached: boolean
    duration_ms?: number
  }[]
  total: number
}

type SettingAssetItem = {
  anchor: string
  label: string
  kind: '人物' | '场景' | '道具'
  reason: string
  asset_id: string
  url: string | null
  thumb_url: string | null
  confirmed: boolean
}

type StoryboardConsistencyIssue = {
  severity: 'fail' | 'warn'
  message: string
}

function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    return `${error.message}${error.hint ? `\n${error.hint}` : ''}`
  }
  return error instanceof Error ? error.message : fallback
}

const STATE_CONFLICT_DIMENSIONS = [
  ['人物姿态', [
    ['站立', /站立|站着|站在|站起|起身|直立/],
    ['坐姿', /坐着|坐在|坐下|坐起|落座/],
    ['躺倒', /仰躺|躺着|躺在|倒地|倒在|贴地/],
    ['跪姿', /跪下|跪在|半跪|双膝着地/],
  ]],
  ['垂直动作', [
    ['下坠', /下坠|坠落|坠下|向下掉|往下落|自由落体/],
    ['上升', /上升|升起|向上移|往上升/],
  ]],
  ['屏幕方向', [
    ['向左', /向左|往左|画面左侧|左移/],
    ['向右', /向右|往右|画面右侧|右移/],
  ]],
] as const

function stateConflictMessages(previousState: string, currentState: string): string[] {
  return STATE_CONFLICT_DIMENSIONS.flatMap(([dimension, values]) => {
    const previousValue = values.find(([, pattern]) => pattern.test(previousState))?.[0]
    const currentValue = values.find(([, pattern]) => pattern.test(currentState))?.[0]
    return previousValue && currentValue && previousValue !== currentValue
      ? [`${dimension}冲突：上一镜为“${previousValue}”，下一镜起始为“${currentValue}”`]
      : []
  })
}

async function captureVideoFrames(videoUrl: string, times: number[]): Promise<string[]> {
  const video = document.createElement('video')
  video.crossOrigin = 'anonymous'
  video.muted = true
  video.playsInline = true
  video.preload = 'auto'

  const waitFor = (eventName: 'loadedmetadata' | 'seeked', timeoutMs: number) =>
    new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(() => {
        cleanup()
        reject(new Error('视频帧读取超时'))
      }, timeoutMs)
      const onEvent = () => {
        cleanup()
        resolve()
      }
      const onError = () => {
        cleanup()
        reject(new Error('视频无法加载或不允许跨域抽帧'))
      }
      const cleanup = () => {
        window.clearTimeout(timer)
        video.removeEventListener(eventName, onEvent)
        video.removeEventListener('error', onError)
      }
      video.addEventListener(eventName, onEvent, { once: true })
      video.addEventListener('error', onError, { once: true })
    })

  video.src = videoUrl
  await waitFor('loadedmetadata', 15000)
  const canvas = document.createElement('canvas')
  canvas.width = video.videoWidth || 720
  canvas.height = video.videoHeight || 1280
  const context = canvas.getContext('2d')
  if (!context) throw new Error('浏览器无法创建帧画布')

  const frames: string[] = []
  for (const requested of times) {
    const time = Math.min(Math.max(0, requested), Math.max(0, video.duration - 0.01))
    video.currentTime = time
    await waitFor('seeked', 8000)
    context.drawImage(video, 0, 0, canvas.width, canvas.height)
    frames.push(canvas.toDataURL('image/jpeg', 0.86))
  }
  video.removeAttribute('src')
  video.load()
  return frames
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

export default function SceneSegmentWorkbench({
  projectId,
  scene,
  plan,
  seg,
  gen,
  voiceAssets,
  onAssetsChanged,
}: {
  projectId: string
  scene: Scene
  plan: SceneVideoPlan
  seg: SceneVideoPlan['segments'][number]
  gen: ReturnType<typeof useGeneration>
  voiceAssets: Asset[]
  onAssetsChanged?: () => Promise<void> | void
}) {
  const sceneId = scene.id
  const [error, setError] = useState<string | null>(null)
  const [showPrompt, setShowPrompt] = useState(false)
  const [showStoryboardPrompt, setShowStoryboardPrompt] = useState(false)
  const [duration, setDuration] = useState(() => pickDuration(seg.target_duration_s))
  const [resolution, setResolution] = useState(seg.resolution || '480P')
  const [renderUrls, setRenderUrls] = useState<Record<string, string>>({})
  const [frameAssets, setFrameAssets] = useState<Asset[]>([])
  const [framesLoading, setFramesLoading] = useState(false)
  const [firstFrameAssetId, setFirstFrameAssetId] = useState('')
  const [lastFrameAssetId, setLastFrameAssetId] = useState('')
  const [continuityReference, setContinuityReference] = useState<ContinuityReference | null>(null)
  const [referenceVideoAssetId, setReferenceVideoAssetId] = useState('')
  const [continuityLoading, setContinuityLoading] = useState(false)
  const [h3Prompt, setH3Prompt] = useState<H3PromptResult | null>(null)
  const [h3Compiling, setH3Compiling] = useState(false)
  const [h3CompileElapsed, setH3CompileElapsed] = useState(0)
  const h3CompilingRef = useRef(false)
  const compiledAudioIdsRef = useRef<string[]>([])
  const [speechPreparing, setSpeechPreparing] = useState(false)
  const [dialogueAudioAssetIds, setDialogueAudioAssetIds] = useState<string[]>([])
  const [feedMode, setFeedMode] = useState<'refs' | 'frames'>('refs')
  const [cutPreviews, setCutPreviews] = useState<CutPreview[]>([])
  const [cutPreviewBusy, setCutPreviewBusy] = useState(false)
  const [cutPreviewError, setCutPreviewError] = useState<string | null>(null)
  const [confirmingAssetId, setConfirmingAssetId] = useState<string | null>(null)
  const [assetPreview, setAssetPreview] = useState<SettingAssetItem | null>(null)
  const [storyboardPreview, setStoryboardPreview] = useState(false)
  const [repairingStoryboardConflict, setRepairingStoryboardConflict] = useState(false)
  const [storyboardRepairMessage, setStoryboardRepairMessage] = useState('')
  const [directorConsoleOpen, setDirectorConsoleOpen] = useState(false)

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
    if (!seg.render_asset_id || renderUrls[seg.id]) return
    void api
      .get<Asset>(`/assets/${seg.render_asset_id}`)
      .then((asset) => setRenderUrls((previous) => ({ ...previous, [seg.id]: asset.url ?? '' })))
      .catch(() => undefined)
  }, [renderUrls, seg.id, seg.render_asset_id])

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
  const firstFrameBusy = seg
    ? !!gen.busy[`first-frame-${seg.id}`] || isActive(firstFrameTask)
    : false
  const lastFrameBusy = seg
    ? !!gen.busy[`last-frame-${seg.id}`] || isActive(lastFrameTask)
    : false
  const videoReady = gen.configured.compshare === true
  const videoUrl = task?.asset_url ?? (seg ? renderUrls[seg.id] : undefined) ?? undefined

  useEffect(() => {
    setCutPreviews([])
    setCutPreviewError(null)
  }, [seg.id, videoUrl])

  const plannedLinkage = useMemo<ShotLinkage[]>(() => {
    let elapsed = 0
    return seg.shots.slice(0, -1).map((shot, index) => {
      elapsed += Number(shot.duration_s || 0)
      const next = seg.shots[index + 1]
      const issues: ShotLinkage['issues'] = []
      if (!shot.state_after || !next.state_before) {
        issues.push({ dimension: 'state', severity: 'warn', message: '缺少终态或起态，无法核对站位、视线、手位和道具' })
      } else {
        issues.push(...stateConflictMessages(shot.state_after, next.state_before).map((message) => ({ dimension: 'state', severity: 'warn', message })))
      }
      if (shot.shot_size === next.shot_size && shot.camera_view === next.camera_view) {
        issues.push({ dimension: 'camera', severity: 'warn', message: '景别和机位同时不变，存在无变化硬切风险' })
      }
      return {
        from_shot: shot.shot_no,
        to_shot: next.shot_no,
        cut_at_seconds: Number(elapsed.toFixed(3)),
        from_state: shot.state_after || '',
        to_state: next.state_before || '',
        status: issues.length ? 'warn' : 'ok',
        issues,
        checks: ['动作相位', '站位与轴线', '视线', '手位与道具', '景别与机位'],
      }
    })
  }, [seg.shots])
  const linkageRows = h3Prompt?.shot_linkage?.length ? h3Prompt.shot_linkage : plannedLinkage
  const cameraContractByShot = useMemo(
    () => new Map((seg.camera_contract?.shots ?? []).map((item) => [item.shot_no, item])),
    [seg.camera_contract?.shots],
  )
  const cameraContractReady = seg.shots.length > 0 && seg.shots.every((shot) => {
    const item = cameraContractByShot.get(shot.shot_no)
    return Boolean(
      item?.camera_position &&
      item.camera_side &&
      item.screen_direction &&
      item.background_anchor,
    )
  })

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

  /**
   * 从故事板显式引用、镜头锚点和正文语义推断本段参考图。
   * 场景先于人物和道具，保证 8 张生图参考上限内始终保留母场景拓扑与子场景执行区。
   */
  const segmentSettingAssets = useMemo(() => {
    if (!plan || !seg) return []
    const sceneItems: SettingAssetItem[] = []
    const characterItems: (SettingAssetItem & { rank: number })[] = []
    const propItems: (SettingAssetItem & { rank: number })[] = []
    const resolveAsset = (anchor: string) => {
      const confirmed = plan.assets[anchor]
      if (confirmed?.asset_id) return { ...confirmed, confirmed: true }
      const pending = plan.pending_assets?.[anchor]
      return pending?.asset_id ? { ...pending, confirmed: false } : null
    }
    const storyboardRefs = (seg.storyboard?.panels ?? []).flatMap((panel) => panel.asset_refs ?? [])
    const storyboardRefText = storyboardRefs.join('\n')
    const shotAnchorText = seg.shots.map((shot) => shot.anchor_character || '').join('\n')
    const narrativeText = [
      ...seg.shots.flatMap((shot) => [
        shot.narrative_function,
        shot.expression,
        shot.emphasis,
        shot.state_before,
        shot.state_after,
        shot.action,
        shot.dialogue,
      ]),
      ...(seg.storyboard?.panels ?? []).flatMap((panel) => [
        panel.description,
        panel.blocking_and_gaze,
      ]),
    ].filter(Boolean).join('\n')
    const referencesSubject = (anchor: string, name: string) =>
      storyboardRefText.includes(anchor) || storyboardRefText.includes(name)
    const anchorsSubject = (anchor: string, name: string) =>
      shotAnchorText.includes(anchor) || shotAnchorText.includes(name)

    for (const c of plan.subjects.characters) {
      const fromStoryboard = referencesSubject(c.anchor, c.name)
      const fromShotAnchor = anchorsSubject(c.anchor, c.name)
      const fromNarrative = narrativeText.includes(c.name) || narrativeText.includes(c.anchor)
      if (!fromStoryboard && !fromShotAnchor && !fromNarrative) continue
      const a = resolveAsset(c.anchor)
      if (a?.asset_id) characterItems.push({
        ...a,
        anchor: c.anchor,
        label: c.name,
        kind: '人物',
        reason: fromStoryboard ? '故事板明确引用' : fromShotAnchor ? '镜头主体锚定' : '动作或台词出现',
        rank: fromStoryboard ? 0 : fromShotAnchor ? 1 : 2,
      })
    }
    const sceneSubject = plan.subjects.scene
    const viewAnchor = sceneSubject.view_anchor || sceneSubject.anchor
    const parentAnchor = sceneSubject.parent_anchor || sceneSubject.anchor
    const hasSeparateSceneView = Boolean(viewAnchor && parentAnchor && viewAnchor !== parentAnchor)
    const sceneReferences = hasSeparateSceneView ? [
      {
        anchor: viewAnchor,
        label: `子场景 · ${[sceneSubject.location, sceneSubject.asset_zone].filter(Boolean).join(' · ')}`,
      },
      {
        anchor: parentAnchor,
        label: `母场景 · ${sceneSubject.asset_location || sceneSubject.location}`,
      },
    ] : [{ anchor: viewAnchor || parentAnchor, label: `场景 · ${sceneSubject.location}` }]
    for (const sceneReference of sceneReferences) {
      const sceneAsset = resolveAsset(sceneReference.anchor)
      if (!sceneAsset?.asset_id) continue
      sceneItems.push({
        ...sceneAsset,
        anchor: sceneReference.anchor,
        label: sceneReference.label,
        kind: '场景',
        reason: sceneReference.anchor === viewAnchor && hasSeparateSceneView ? '本场可执行区域' : hasSeparateSceneView ? '空间拓扑继承' : '本场空间锁定',
      })
    }
    for (const p of plan.subjects.props) {
      const propText = JSON.stringify(p)
      const isMahjongProp = /麻将|条筒|牌具|牌组/.test(propText)
      const segmentUsesMahjong = /麻将|[一二三四五六七八九]筒|[一二三四五六七八九]条|牌墙|弃牌|胡牌|碰牌|杠牌/.test(narrativeText)
      const fromStoryboard = referencesSubject(p.anchor, p.name)
      const fromNarrative = narrativeText.includes(p.name) || narrativeText.includes(p.anchor)
      const fromStorySemantics = isMahjongProp && segmentUsesMahjong
      if (!fromStoryboard && !fromNarrative && !fromStorySemantics) continue
      const a = resolveAsset(p.anchor)
      if (a?.asset_id) propItems.push({
        ...a,
        anchor: p.anchor,
        label: p.name,
        kind: '道具',
        reason: fromStoryboard ? '故事板明确引用' : fromNarrative ? '镜头动作出现' : '剧情语义推断',
        rank: fromStoryboard ? 0 : fromNarrative ? 1 : 2,
      })
    }
    const items: SettingAssetItem[] = [
      ...sceneItems,
      ...characterItems.sort((left, right) => left.rank - right.rank),
      ...propItems.sort((left, right) => left.rank - right.rank),
    ]
    return items
      .filter((item, index) => items.findIndex((other) => other.asset_id === item.asset_id) === index)
      .slice(0, 9)
  }, [plan, seg])

  const missingSceneReferences = useMemo(() => {
    if (!plan) return []
    const sceneSubject = plan.subjects.scene
    const resolveExists = (anchor: string) => Boolean(
      anchor && (plan.assets[anchor]?.asset_id || plan.pending_assets?.[anchor]?.asset_id),
    )
    const viewAnchor = sceneSubject.view_anchor || sceneSubject.anchor
    const parentAnchor = sceneSubject.parent_anchor || sceneSubject.anchor
    const hasSeparateSceneView = Boolean(viewAnchor && parentAnchor && viewAnchor !== parentAnchor)
    const refs = hasSeparateSceneView ? [
      { anchor: viewAnchor, label: `子场景“${sceneSubject.location}”` },
      { anchor: parentAnchor, label: `母场景“${sceneSubject.asset_location || sceneSubject.location}”` },
    ] : [{ anchor: viewAnchor || parentAnchor, label: `场景“${sceneSubject.location}”` }]
    return refs
      .filter((item, index, all) => item.anchor && all.findIndex((other) => other.anchor === item.anchor) === index)
      .filter((item) => !resolveExists(item.anchor))
      .map((item) => item.label)
  }, [plan])

  /**
   * 故事板图只能作为弱参考。先核对其结构合同与正式镜头；硬冲突时保留图片供查看，
   * 但从 H3 参考素材中自动移除，避免视觉参考与动态提示词互相拉扯。
   */
  const storyboardConsistency = useMemo(() => {
    const issues: StoryboardConsistencyIssue[] = []
    if (!seg.storyboard) return { status: 'none' as const, issues }
    const panels = seg.storyboard.panels ?? []
    const shotsByNo = new Map(seg.shots.map((shot) => [shot.shot_no, shot]))
    const panelShotNos = new Set(panels.map((panel) => panel.shot_no))
    const availableSubjects = new Set(
      segmentSettingAssets
        .filter((asset) => asset.confirmed)
        .flatMap((asset) => [asset.anchor, asset.label.replace(/^(?:子场景|母场景|场景)\s*·\s*/, '')]),
    )
    const subjectAvailable = (reference: string) => {
      const subjectName = reference.replace(/^(?:图)?@?(?:CHR|SCN|PRP)[-:：]/i, '').trim()
      if (!subjectName || subjectName === '待绑定') return false
      return [...availableSubjects].some((value) => value.includes(subjectName) || subjectName.includes(value))
    }

    for (const shot of seg.shots) {
      if (!panelShotNos.has(shot.shot_no)) {
        issues.push({ severity: 'fail', message: `故事板缺少镜头 ${shot.shot_no} 的动作相位` })
      }
    }
    for (const [index, panel] of panels.entries()) {
      const shot = shotsByNo.get(panel.shot_no)
      if (!shot) {
        issues.push({ severity: 'fail', message: `格 ${index + 1} 引用了不存在的镜头 ${panel.shot_no}` })
        continue
      }
      const panelText = [panel.description, panel.blocking_and_gaze, ...(panel.asset_refs ?? [])].join(' ')
      const anchorCharacter = (shot.anchor_character || '').trim()
      const characterSubject = plan.subjects.characters.find(
        (character) => character.anchor === anchorCharacter || character.name === anchorCharacter,
      )
      const characterAliases = [anchorCharacter, characterSubject?.anchor, characterSubject?.name].filter(Boolean) as string[]
      if (anchorCharacter && !characterAliases.some((alias) => panelText.includes(alias))) {
        issues.push({ severity: 'fail', message: `格 ${index + 1} 未绑定镜头 ${shot.shot_no} 主体“${anchorCharacter}”` })
      }
      for (const ref of panel.asset_refs ?? []) {
        if (/^(?:图)?@?(?:CHR|SCN|PRP)[-:：]/i.test(ref) && !subjectAvailable(ref)) {
          issues.push({ severity: 'fail', message: `格 ${index + 1} 引用了未确认或不存在的资产“${ref}”` })
        }
      }
      const expectedState = panel.phase === '起始'
        ? shot.state_before
        : panel.phase === '出口'
          ? shot.state_after
          : ''
      if (expectedState) {
        for (const conflict of stateConflictMessages(expectedState, panelText)) {
          issues.push({ severity: 'fail', message: `格 ${index + 1} 与镜头 ${shot.shot_no} 状态冲突：${conflict}` })
        }
      }
    }

    const entranceText = Object.values(seg.storyboard.entrance_frame ?? {}).join(' ')
    const exitText = Object.values(seg.storyboard.exit_frame ?? {}).join(' ')
    const firstShot = seg.shots[0]
    const lastShot = seg.shots.at(-1)
    if (firstShot?.state_before && entranceText) {
      for (const conflict of stateConflictMessages(firstShot.state_before, entranceText)) {
        issues.push({ severity: 'fail', message: `入口帧与镜头 1 冲突：${conflict}` })
      }
    }
    if (lastShot?.state_after && exitText) {
      for (const conflict of stateConflictMessages(lastShot.state_after, exitText)) {
        issues.push({ severity: 'fail', message: `出口帧与末镜冲突：${conflict}` })
      }
    }
    if (storyboardAssetId && !storyboardAssetStale && !storyboardAssetUnsafe) {
      issues.push({ severity: 'warn', message: '结构合同已核对；故事板图片仍是弱参考，像素内容不替代人物、场景和道具设定图' })
    }
    return {
      status: issues.some((issue) => issue.severity === 'fail') ? 'fail' as const : 'ok' as const,
      issues,
    }
  }, [plan.subjects.characters, seg, segmentSettingAssets, storyboardAssetId, storyboardAssetStale, storyboardAssetUnsafe])

  const usableStoryboardAssetId = storyboardConsistency.status === 'fail' ? null : storyboardAssetId

  const repairStoryboardConflict = async () => {
    if (repairingStoryboardConflict) return
    setError(null)
    setStoryboardRepairMessage('')
    setRepairingStoryboardConflict(true)
    try {
      const result = await api.post<{ message: string }>(`/segments/${seg.id}/repair-storyboard-contract`)
      await onAssetsChanged?.()
      setStoryboardRepairMessage(result.message)
    } catch (repairError) {
      setError(errorText(repairError, '重建本场分镜失败'))
    } finally {
      setRepairingStoryboardConflict(false)
    }
  }

  const settingAssetIds = useMemo(
    () => segmentSettingAssets.filter((item) => item.confirmed).map((item) => item.asset_id),
    [segmentSettingAssets],
  )
  const pendingSettingAssets = useMemo(
    () => segmentSettingAssets.filter((item) => !item.confirmed),
    [segmentSettingAssets],
  )

  useEffect(() => {
    if (!assetPreview && !storyboardPreview) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setAssetPreview(null)
        setStoryboardPreview(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [assetPreview, storyboardPreview])

  const confirmSettingAsset = useCallback(async (assetId: string) => {
    if (confirmingAssetId) return
    setConfirmingAssetId(assetId)
    setError(null)
    try {
      await api.post<Asset>(`/assets/${assetId}/confirm`, {})
      await onAssetsChanged?.()
    } catch (confirmError) {
      setError(errorText(confirmError, '设定图确认失败'))
    } finally {
      setConfirmingAssetId(null)
    }
  }, [confirmingAssetId, onAssetsChanged])

  const speakingCharacters = useMemo(() => {
    const speakers = new Set<string>()
    for (const shot of seg.shots) {
      if (!shot.dialogue?.trim()) continue
      const anchor = shot.anchor_character || ''
      for (const character of plan.subjects.characters) {
        if (
          anchor === character.anchor ||
          anchor === character.name ||
          anchor.includes(character.name) ||
          shot.dialogue.startsWith(`${character.name}：`) ||
          shot.dialogue.startsWith(`${character.name}:`)
        ) {
          speakers.add(character.anchor)
        }
      }
    }
    return plan.subjects.characters.filter((character) => speakers.has(character.anchor))
  }, [plan.subjects.characters, seg.shots])

  const voiceAssignments = useMemo(() => {
    const assigned: Record<string, string> = {}
    for (const character of plan.subjects.characters) {
      const sid = subjectId('character', character.name)
      const asset = voiceAssets.find(
        (item) =>
          item.role === 'voice' &&
          (item.target_id === sid || item.anchor_code === character.anchor),
      )
      if (asset) assigned[character.anchor] = asset.id
    }
    return assigned
  }, [plan.subjects.characters, voiceAssets])

  const referenceAudioAssetIds = useMemo(
    () =>
      [...new Set(speakingCharacters.map((character) => voiceAssignments[character.anchor]).filter(Boolean))],
    [speakingCharacters, voiceAssignments],
  )

  const effectiveAudioAssetIds = dialogueAudioAssetIds.length > 0
    ? dialogueAudioAssetIds
    : referenceAudioAssetIds

  useEffect(() => {
    setDialogueAudioAssetIds([])
    compiledAudioIdsRef.current = []
  }, [seg.id, referenceAudioAssetIds.join('|')])

  /** 视频参考图：上一段真实尾帧优先，再补故事板和设定图；H3 总计最多 9 张图。 */
  const referenceAssetIds = useMemo(
    () =>
      [
        ...new Set([
          ...(continuityReference?.assetId ? [continuityReference.assetId] : []),
          ...(usableStoryboardAssetId ? [usableStoryboardAssetId] : []),
          ...settingAssetIds,
        ]),
      ].slice(0, 9),
    [continuityReference?.assetId, usableStoryboardAssetId, settingAssetIds],
  )

  /** 只列出紧邻上一段的成片；轮询任务一落地就立即可选，无需刷新方案。 */
  const previousVideoOptions = useMemo(
    () => {
      const previous = plan.segments.find((item) => item.segment_no === seg.segment_no - 1)
      if (!previous) return []
      const latestTask = gen.tasks.find(
        (item) =>
          item.kind === 'video' &&
          item.target_kind === 'segment' &&
          item.target_id === previous.id &&
          item.status === 'succeeded' &&
          item.asset_id,
      )
      const assetId = latestTask?.asset_id ?? previous.render_asset_id
      return assetId
        ? [{ assetId, segmentNo: previous.segment_no, immediate: true }]
        : []
    },
    [gen.tasks, plan.segments, seg.segment_no],
  )

  useEffect(() => {
    const immediate = previousVideoOptions.find((item) => item.immediate)
    setReferenceVideoAssetId(immediate?.assetId ?? '')
  }, [seg.id, previousVideoOptions])

  useEffect(() => {
    setH3Prompt(null)
  }, [seg?.id, feedMode, firstFrameAssetId, lastFrameAssetId, referenceAssetIds, referenceVideoAssetId, referenceAudioAssetIds, gen.llmModel])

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

  const loadContinuityReference = useCallback(async () => {
    if (seg.segment_no <= 1) {
      setContinuityReference(null)
      return
    }
    setContinuityLoading(true)
    try {
      const report = await api.get<SeamReport>(`/scenes/${sceneId}/seam-report`)
      const seam = report.seams.find((item) => item.next_segment_no === seg.segment_no)
      setContinuityReference(
        seam?.seam_ready && seam.seam_asset_id
          ? {
              assetId: seam.seam_asset_id,
              thumbUrl: seam.seam_thumb_url,
              previousSegmentNo: seam.prev_segment_no,
            }
          : null,
      )
    } catch {
      setContinuityReference(null)
    } finally {
      setContinuityLoading(false)
    }
  }, [sceneId, seg])

  useEffect(() => {
    void loadContinuityReference()
  }, [loadContinuityReference])

  const loadFrameAssets = useCallback(async () => {
    if (!seg || feedMode !== 'frames') return
    setFramesLoading(true)
    try {
      const assetsResult = await api.get<{ items: Asset[] }>(`/projects/${projectId}/assets?kind=image&limit=200`)
      setFrameAssets(
        assetsResult.items.filter(
          (asset) =>
            asset.role === 'keyframe' ||
            ['segment_first_frame', 'segment_last_frame', 'seam', 'shot'].includes(
              asset.target_kind ?? '',
            ),
        ),
      )
      setFirstFrameAssetId(firstFrameTask?.asset_id ?? continuityReference?.assetId ?? '')
      setLastFrameAssetId(lastFrameTask?.asset_id ?? '')
    } catch (loadError) {
      setError(errorText(loadError, '首尾帧素材加载失败'))
    } finally {
      setFramesLoading(false)
    }
  }, [continuityReference?.assetId, feedMode, firstFrameTask?.asset_id, lastFrameTask?.asset_id, projectId, seg])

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
        referenceVideoAssetIds: [] as string[],
        referenceAudioAssetIds: [] as string[],
      }
    }
    const referenceVideoAssetIds = referenceVideoAssetId ? [referenceVideoAssetId] : []
    const maxReferenceImages = Math.max(
      0,
      Math.min(9, 12 - referenceVideoAssetIds.length - effectiveAudioAssetIds.length),
    )
    return {
      firstFrameAssetId: undefined,
      lastFrameAssetId: undefined,
      referenceAssetIds: referenceAssetIds.slice(0, maxReferenceImages),
      referenceVideoAssetIds,
      referenceAudioAssetIds: effectiveAudioAssetIds,
    }
  }, [feedMode, firstFrameAssetId, lastFrameAssetId, referenceAssetIds, referenceVideoAssetId, effectiveAudioAssetIds])

  const prepareDialogueAudios = async (): Promise<string[]> => {
    if (feedMode !== 'refs' || speakingCharacters.length === 0) return feedArgs.referenceAudioAssetIds
    const voices = speakingCharacters.flatMap((character) => {
      const assetId = voiceAssignments[character.anchor]
      return assetId
        ? [{ asset_id: assetId, character_name: character.name, character_anchor: character.anchor }]
        : []
    })
    if (voices.length === 0) return []
    setSpeechPreparing(true)
    try {
      const result = await api.post<DialogueAudioResult>(`/segments/${seg.id}/dialogue-audios`, { voices })
      const audioIds = [...new Set(result.items.map((item) => item.asset_id).filter(Boolean))]
      setDialogueAudioAssetIds(audioIds)
      return audioIds
    } finally {
      setSpeechPreparing(false)
    }
  }

  const compileH3 = async (): Promise<H3PromptResult | null> => {
    if (!seg || duration === 0 || h3CompilingRef.current) return null
    if (feedArgs.referenceAudioAssetIds.length > 3) {
      setError('H3 单段最多绑定 3 个人物音色；请重新拆分这个生成段')
      return null
    }
    if (feedMode === 'refs' && seg.segment_no > 1) {
      if (continuityLoading && !referenceVideoAssetId) {
        setError('正在检查上一段尾帧，请稍后再试')
        return null
      }
      if (!continuityReference && !referenceVideoAssetId) {
        setError(
          `第 ${seg.segment_no} 段需要关联上一段视频或真实尾帧\n请先生成第 ${seg.segment_no - 1} 段视频，再选择关联视频`,
        )
        return null
      }
    }
    h3CompilingRef.current = true
    setError(null)
    try {
      const preparedAudioIds = await prepareDialogueAudios()
      if (preparedAudioIds.length > 3) {
        setError('H3 单段最多绑定 3 个人物音色；请重新拆分这个生成段')
        return null
      }
      const referenceVideoAssetIds = feedArgs.referenceVideoAssetIds
      const maxReferenceImages = Math.max(
        0,
        Math.min(9, 12 - referenceVideoAssetIds.length - preparedAudioIds.length),
      )
      const currentFeedArgs = {
        ...feedArgs,
        referenceAssetIds: feedArgs.referenceAssetIds.slice(0, maxReferenceImages),
        referenceAudioAssetIds: preparedAudioIds,
      }
      compiledAudioIdsRef.current = preparedAudioIds
      setH3Compiling(true)
      const result = await api.post<H3PromptResult>(`/segments/${seg.id}/h3-prompt`, {
        first_frame_asset_id: currentFeedArgs.firstFrameAssetId,
        last_frame_asset_id: currentFeedArgs.lastFrameAssetId,
        reference_asset_ids: currentFeedArgs.referenceAssetIds,
        reference_video_asset_ids: currentFeedArgs.referenceVideoAssetIds,
        reference_audio_asset_ids: currentFeedArgs.referenceAudioAssetIds,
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
      setSpeechPreparing(false)
    }
  }

  const submitVideo = async (force = false) => {
    if (!plan || !seg || duration === 0 || missingSceneReferences.length > 0) return
    const compiled = h3Prompt ?? (await compileH3())
    if (!compiled) return
    const audioIds = compiledAudioIdsRef.current.length > 0
      ? compiledAudioIdsRef.current
      : feedArgs.referenceAudioAssetIds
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
        referenceVideoAssetIds: feedArgs.referenceVideoAssetIds,
        referenceAudioAssetIds: audioIds,
        force,
      },
      `vid-${seg.id}`,
    )
  }

  const submitStoryboard = (force = false) => {
    if (!seg?.storyboard?.clean_grid_prompt || missingSceneReferences.length > 0) return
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

  const verifyShotCuts = async () => {
    if (!videoUrl || linkageRows.length === 0) return
    setCutPreviewBusy(true)
    setCutPreviewError(null)
    try {
      const times = linkageRows.flatMap((item) => [
        Math.max(0, item.cut_at_seconds - 0.08),
        item.cut_at_seconds + 0.08,
      ])
      const frames = await captureVideoFrames(videoUrl, times)
      setCutPreviews(
        linkageRows.map((item, index) => ({
          fromShot: item.from_shot,
          toShot: item.to_shot,
          cutAt: item.cut_at_seconds,
          before: frames[index * 2],
          after: frames[index * 2 + 1],
        })),
      )
    } catch (previewError) {
      setCutPreviewError(errorText(previewError, '切点画面提取失败'))
    } finally {
      setCutPreviewBusy(false)
    }
  }

  return (
    <>
      <CameraDirectorConsole
        open={directorConsoleOpen}
        segment={seg}
        sceneImageUrl={(() => {
          const sceneAsset = segmentSettingAssets.find((item) => item.kind === '场景')
          return sceneAsset?.url || sceneAsset?.thumb_url || null
        })()}
        onClose={() => setDirectorConsoleOpen(false)}
        onSaved={onAssetsChanged}
      />
      {error && (
        <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/65 p-4 backdrop-blur-[2px]" onClick={() => setError(null)}>
          <div role="dialog" aria-modal="true" className="w-full max-w-md rounded-xl border border-bad/45 bg-surface p-4 shadow-2xl" onClick={(event) => event.stopPropagation()}>
            <h3 className="text-sm font-semibold text-ink">操作未完成</h3>
            <p className="mt-2 whitespace-pre-line text-[12px] leading-relaxed text-ink-dim">{error}</p>
            <div className="mt-4 flex justify-end"><button className="btn-primary px-4 py-1.5 text-[12px]" onClick={() => setError(null)}>知道了</button></div>
          </div>
        </div>
      )}
      {assetPreview && (
        <div
          className="fixed inset-0 z-[130] flex items-center justify-center bg-black/85 p-3 backdrop-blur-sm sm:p-6"
          onClick={() => setAssetPreview(null)}
          role="presentation"
        >
          <div
            className="flex max-h-full w-full max-w-6xl flex-col overflow-hidden rounded-xl border border-border bg-canvas shadow-2xl"
            onClick={(event) => event.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label={`${assetPreview.label}资产预览`}
          >
            <div className="flex min-w-0 items-center gap-2 border-b border-border px-3 py-2.5">
              <span className="truncate text-xs font-medium text-ink">{assetPreview.label}</span>
              <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] text-accent">{assetPreview.kind}</span>
              <span className={`rounded px-1.5 py-0.5 text-[9px] ${assetPreview.confirmed ? 'bg-ok/10 text-ok' : 'bg-warn/10 text-warn'}`}>
                {assetPreview.confirmed ? '已确认' : '待确认'}
              </span>
              <button
                type="button"
                onClick={() => setAssetPreview(null)}
                className="ml-auto rounded px-2 py-1 text-ink-faint transition hover:bg-white/[0.06] hover:text-ink"
                aria-label="关闭资产预览"
              >
                ✕
              </button>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-black/45 p-3">
              <img
                src={assetPreview.url || assetPreview.thumb_url || ''}
                alt={assetPreview.label}
                className="max-h-[78vh] max-w-full rounded object-contain"
              />
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border px-3 py-2 text-[9px] text-ink-faint">
              <span className="text-accent/80">{assetPreview.anchor}</span>
              <span className="font-mono">{assetPreview.asset_id}</span>
              <span>关联依据：{assetPreview.reason}</span>
              <span className="ml-auto">点击空白处或按 Esc 关闭</span>
            </div>
          </div>
        </div>
      )}
      {storyboardPreview && storyboardUrl && (
        <div
          className="fixed inset-0 z-[130] flex items-center justify-center bg-black/85 p-3 backdrop-blur-sm sm:p-6"
          onClick={() => setStoryboardPreview(false)}
          role="presentation"
        >
          <div
            className="flex max-h-full w-full max-w-7xl flex-col overflow-hidden rounded-xl border border-border bg-canvas shadow-2xl"
            onClick={(event) => event.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label={`第${seg.segment_no}段故事板大图`}
          >
            <div className="flex min-w-0 items-center gap-2 border-b border-border px-3 py-2.5">
              <span className="truncate text-xs font-medium text-ink">第 {seg.segment_no} 段故事板</span>
              <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] text-accent">
                {seg.storyboard?.panel_count ?? 0} 格 · {seg.storyboard?.layout || '动作相位'}
              </span>
              <button
                type="button"
                onClick={() => setStoryboardPreview(false)}
                className="ml-auto rounded px-2 py-1 text-ink-faint transition hover:bg-white/[0.06] hover:text-ink"
                aria-label="关闭故事板预览"
              >
                ✕
              </button>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-black/45 p-3">
              <img
                src={storyboardUrl}
                alt={`第${seg.segment_no}段故事板`}
                className="max-h-[82vh] max-w-full rounded object-contain"
              />
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border px-3 py-2 text-[9px] text-ink-faint">
              <span>整段动作相位预演图</span>
              <span>参考资产由故事板引用、镜头主体与空间层级自动关联</span>
              <span className="ml-auto">点击空白处或按 Esc 关闭</span>
            </div>
          </div>
        </div>
      )}
    <div className="w-full min-w-0 max-w-full overflow-hidden rounded-xl border border-accent/25 bg-accent/[0.015]">
      <div className="flex min-w-0 flex-wrap items-center gap-2 border-b border-accent/20 bg-accent/[0.04] px-3 py-2">
        <span className="text-[11px] font-medium text-ink">当前生成段 {seg.segment_no}</span>
        <span className="rounded bg-accent/10 px-1.5 py-0.5 font-mono text-[9px] text-accent">{seg.target_duration_s}s</span>
        <span className="rounded bg-surface px-1.5 py-0.5 text-[9px] text-ink-dim">{seg.shots.length} 镜头</span>
        <span className="rounded bg-surface px-1.5 py-0.5 text-[9px] text-ink-dim">输出 1 条视频</span>
        <span className="ml-auto text-[9px] text-ink-faint">剧本节拍 {seg.beat_start}–{seg.beat_end}</span>
      </div>

      <div className="grid min-w-0 max-w-full items-start gap-2 overflow-hidden p-2 lg:grid-cols-2 xl:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)_minmax(0,0.95fr)]">
        <section className="min-w-0 max-w-full overflow-hidden rounded-lg border border-border-soft bg-surface/35 p-2.5">
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <span className="text-[10px] font-medium text-ink">故事板图</span>
            <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] text-accent">
              漫剧老李 · {ROUTE_LABELS[seg.storyboard_route] || '文戏拆镜'}
            </span>
            {seg.storyboard && <span className="font-mono text-[9px] text-ink-faint">{seg.storyboard.panel_count} 格</span>}
            {storyboardAssetId && storyboardConsistency.status === 'ok' && (
              <span className="rounded bg-ok/10 px-1.5 py-0.5 text-[8px] text-ok">结构一致 · 弱参考</span>
            )}
            {storyboardAssetId && storyboardConsistency.status === 'fail' && (
              <span className="rounded bg-bad/10 px-1.5 py-0.5 text-[8px] text-bad">存在冲突 · 已停用引用</span>
            )}
          </div>

          {seg.storyboard ? (
            <>
              <div className="relative flex min-h-56 items-center justify-center overflow-hidden rounded-md border border-border-soft bg-black/25">
                {storyboardUrl ? (
                  <button
                    type="button"
                    onClick={() => setStoryboardPreview(true)}
                    className="group relative flex w-full items-center justify-center overflow-hidden"
                    title="查看故事板大图"
                  >
                    <img src={storyboardUrl} alt={`第${seg.segment_no}段故事板`} className="max-h-[420px] w-full max-w-full object-contain transition duration-200 group-hover:scale-[1.01]" />
                    <span className="absolute inset-0 flex items-center justify-center bg-black/0 text-[10px] text-transparent transition group-hover:bg-black/35 group-hover:text-white">
                      查看大图
                    </span>
                  </button>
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
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/70 text-[10px] text-white" aria-live="polite">
                    <span className="h-5 w-5 animate-spin rounded-full border-2 border-accent border-t-transparent" />
                    <span className="text-accent">
                      {storyboardBusy && !storyboardRunning
                        ? '故事板提交中…'
                        : `故事板${generationStatusLabel(storyboardTask)} ${storyboardTask?.progress ?? 0}%`}
                    </span>
                    {storyboardUrl && <span className="text-[8px] text-white/55">旧图会在新图完成后自动替换</span>}
                  </div>
                )}
              </div>
              <p className="mt-1.5 text-[9px] leading-relaxed text-ink-faint">一张图预演整段动作相位，不等于逐镜出图，也不会直接当首帧。</p>
              {storyboardConsistency.issues.length > 0 && (
                <details className={`mt-1.5 rounded border px-2 py-1.5 text-[8px] ${storyboardConsistency.status === 'fail' ? 'border-bad/35 bg-bad/5 text-bad' : 'border-border-soft text-ink-faint'}`}>
                  <summary className="cursor-pointer font-medium">
                    故事板与视频提示词一致性 · {storyboardConsistency.status === 'fail' ? `${storyboardConsistency.issues.filter((issue) => issue.severity === 'fail').length} 项冲突` : '结构通过'}
                  </summary>
                  <div className="mt-1 space-y-1 leading-relaxed">
                    {storyboardConsistency.issues.map((issue, index) => (
                      <p key={`${issue.severity}-${index}`}>{issue.severity === 'fail' ? '阻断：' : '说明：'}{issue.message}</p>
                    ))}
                  </div>
                  {storyboardConsistency.status === 'fail' && (
                    <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-bad/20 pt-2">
                      <p className="min-w-0 flex-1 text-ink-dim">需要按正式镜头重建本场分镜结构；只重出故事板图片无法修复。</p>
                      <button
                        type="button"
                        disabled={repairingStoryboardConflict}
                        onClick={() => void repairStoryboardConflict()}
                        className="inline-flex h-7 items-center justify-center rounded border border-bad/45 bg-bad/10 px-2.5 text-[9px] font-medium text-bad transition hover:bg-bad/15 disabled:opacity-50"
                      >
                        {repairingStoryboardConflict ? '正在修复…' : '按正式镜头修复'}
                      </button>
                    </div>
                  )}
                </details>
              )}
              {storyboardRepairMessage && (
                <p className="mt-1.5 rounded border border-ok/30 bg-ok/5 px-2 py-1.5 text-[8px] leading-relaxed text-ok">{storyboardRepairMessage}</p>
              )}
              <div className="mt-2 grid min-w-0 grid-cols-2 gap-1 rounded-md border border-border-soft bg-black/15 p-1">
                <button
                  className={`inline-flex h-8 min-w-0 items-center justify-center gap-1.5 rounded px-2 text-[10px] font-medium transition-colors disabled:cursor-not-allowed disabled:bg-transparent disabled:text-ink-faint ${
                    storyboardUrl
                      ? 'bg-white/[0.055] text-ink-dim hover:bg-white/[0.09] hover:text-ink'
                      : 'bg-accent/[0.12] text-accent hover:bg-accent/[0.18]'
                  }`}
                  disabled={storyboardBusy || storyboardRunning || repairingStoryboardConflict || missingSceneReferences.length > 0}
                  onClick={() => {
                    if (storyboardConsistency.status === 'fail') {
                      void repairStoryboardConflict()
                      return
                    }
                    submitStoryboard(Boolean(storyboardUrl))
                  }}
                >
                  {(storyboardBusy || storyboardRunning) ? (
                    <span className="h-3 w-3 animate-spin rounded-full border border-current border-t-transparent" />
                  ) : (
                    <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 fill-none stroke-current" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                      {storyboardUrl ? (
                        <><path d="M13.2 5.8A5.5 5.5 0 1 0 13 10.7" /><path d="M13.2 2.8v3h-3" /></>
                      ) : (
                        <><path d="M3 3.5h10v9H3z" /><path d="m6.5 6 3.5 2-3.5 2z" /></>
                      )}
                    </svg>
                  )}
                  <span className="truncate">
                    {repairingStoryboardConflict
                      ? '修复结构中…'
                      : storyboardBusy || storyboardRunning
                      ? '生成中…'
                      : missingSceneReferences.length > 0
                        ? '先补场景资产'
                        : storyboardConsistency.status === 'fail'
                          ? '修复分镜冲突'
                          : storyboardUrl
                          ? '重新生成'
                          : '生成故事板'}
                  </span>
                </button>
                <button
                  className={`inline-flex h-8 min-w-0 items-center justify-center gap-1.5 rounded px-2 text-[10px] transition-colors ${showStoryboardPrompt ? 'bg-white/[0.055] text-ink' : 'text-ink-dim hover:bg-white/[0.055] hover:text-ink'}`}
                  onClick={() => setShowStoryboardPrompt((value) => !value)}
                >
                  <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 fill-none stroke-current" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M4 2.5h5l3 3v8H4z" /><path d="M9 2.5v3h3M6 8h4M6 10.5h4" />
                  </svg>
                  <span className="truncate">{showStoryboardPrompt ? '收起提示词' : '查看提示词'}</span>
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

        <section className="min-w-0 max-w-full overflow-hidden rounded-lg border border-border-soft bg-surface/35 p-2.5">
          <div className="mb-2 flex items-center gap-2">
            <span className="text-[10px] font-medium text-ink">分镜提示词</span>
            <span className="text-[9px] text-ink-faint">{seg.shots.length} 镜 · 按顺序合并成一份 H3 提示词</span>
          </div>
          <div className="mb-2 rounded-md border border-border-soft bg-canvas/45 px-2 py-1.5 text-[8px] leading-relaxed text-ink-faint">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-[9px] text-ink-dim">镜头连续性</span>
              <span className={`rounded px-1.5 py-0.5 ${cameraContractReady ? 'bg-ok/10 text-ok' : 'bg-white/[0.055] text-ink-dim'}`}>
                {cameraContractReady ? '已自动锁定' : '已兼容旧分镜'}
              </span>
              <span>自动保持人物方向、左右位置与背景关系，避免镜头跳位。</span>
              <button
                type="button"
                onClick={() => setDirectorConsoleOpen(true)}
                className="ml-auto rounded border border-accent/30 bg-accent/[0.08] px-2 py-1 text-[8px] font-medium text-accent hover:bg-accent/[0.14]"
              >
                打开导演台
              </button>
            </div>
            {(seg.camera_contract?.axis || seg.camera_contract?.blocking || !cameraContractReady) && (
              <details className="mt-1.5 rounded border border-border-soft bg-surface/35 px-2 py-1">
                <summary className="cursor-pointer text-ink-faint hover:text-ink-dim">查看控制细节</summary>
                <div className="mt-1 max-h-40 space-y-1 overflow-y-auto pr-1">
                  {!cameraContractReady && <p>这份旧分镜没有逐镜记录空间数据；生成时会继承前镜已经建立的位置和方向。</p>}
                  {seg.camera_contract?.axis && <p><span className="text-ink-dim">拍摄基准：</span>{seg.camera_contract.axis}</p>}
                  {seg.camera_contract?.blocking && <p><span className="text-ink-dim">人物调度：</span>{seg.camera_contract.blocking}</p>}
                </div>
              </details>
            )}
          </div>
          <div className="space-y-1.5">
            {seg.shots.map((shot) => {
              const cameraContract = cameraContractByShot.get(shot.shot_no)
              return (
              <article key={`${seg.id}-${shot.shot_no}`} className="min-w-0 max-w-full overflow-hidden rounded-md border border-border-soft bg-surface/55 p-2">
                <div className="flex flex-wrap items-center gap-1.5 text-[9px]">
                  <span className="font-medium text-accent">镜 {shot.shot_no}</span>
                  <span className="rounded bg-canvas px-1 py-0.5 font-mono text-ink-dim">{shot.duration_s}s</span>
                  <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.shot_size}</span>
                  <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.camera_view}</span>
                  <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.camera_move}</span>
                </div>
                {cameraContract && (
                  <details className="mt-1.5 rounded border border-border-soft bg-canvas/55 px-1.5 py-1 text-[8px] leading-relaxed text-ink-faint">
                    <summary className="cursor-pointer hover:text-ink-dim">查看本镜位置控制</summary>
                    <div className="mt-1 grid gap-1 sm:grid-cols-2">
                      <p><span className="text-ink-dim">摄影机：</span>{cameraContract.camera_position}</p>
                      <p><span className="text-ink-dim">拍摄侧：</span>{cameraContract.camera_side}</p>
                      <p><span className="text-ink-dim">画面方向：</span>{cameraContract.screen_direction}</p>
                      <p><span className="text-ink-dim">背景参照：</span>{cameraContract.background_anchor}</p>
                    </div>
                  </details>
                )}
                {shot.narrative_function && <p className="mt-1 text-[9px] text-ink-faint">职责：{shot.narrative_function}</p>}
                {shot.action && <p className="mt-1 break-words text-[10px] leading-relaxed text-ink-dim">{shot.action}</p>}
                {shot.dialogue && <p className="mt-1 break-words border-l-2 border-accent/45 pl-2 text-[10px] leading-relaxed text-ink">{shot.dialogue}</p>}
                {(shot.state_before || shot.state_after) && <p className="mt-1 text-[9px] text-ink-faint">{shot.state_before || '起始状态'} → {shot.state_after || '结束状态'}</p>}
              </article>
              )
            })}
          </div>

          {linkageRows.length > 0 && (
            <div className="mt-2 overflow-hidden rounded border border-border-soft bg-canvas/70">
              <div className="flex items-center gap-2 border-b border-border-soft px-2 py-1.5">
                <span className="text-[10px] font-medium text-ink">镜头衔接预检</span>
                <span className="text-[8px] text-ink-faint">对齐切点、终态→起态和机位变化</span>
                <span className={`ml-auto text-[8px] ${linkageRows.some((item) => item.status === 'warn') ? 'text-warn' : 'text-ok'}`}>
                  {linkageRows.some((item) => item.status === 'warn') ? `${linkageRows.filter((item) => item.status === 'warn').length} 处待桥接` : '结构已对齐'}
                </span>
              </div>
              <div className="divide-y divide-border-soft">
                {linkageRows.map((item) => (
                  <details key={`${item.from_shot}-${item.to_shot}`} className="group px-2 py-1.5">
                    <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[9px]">
                      <span className={`h-1.5 w-1.5 rounded-full ${item.status === 'ok' ? 'bg-ok' : 'bg-warn'}`} />
                      <span className="font-medium text-ink">镜 {item.from_shot} → 镜 {item.to_shot}</span>
                      <span className="font-mono text-ink-faint">{item.cut_at_seconds.toFixed(2)}s 切换</span>
                      <span className="ml-auto text-ink-faint group-open:text-accent">详情</span>
                    </summary>
                    <div className="mt-1.5 space-y-1 pl-3 text-[8px] leading-relaxed text-ink-faint">
                      <p><span className="text-ink-dim">终态：</span>{item.from_state || '未填写'}</p>
                      <p><span className="text-ink-dim">起态：</span>{item.to_state || '未填写'}</p>
                      {item.issues.map((issue, issueIndex) => (
                        <p key={`${issue.dimension}-${issueIndex}`} className="text-warn">{issue.message}</p>
                      ))}
                      <p>编译时会强制下一镜先承接姿态、视线、手位、道具和未完动作，再进入新节拍。</p>
                    </div>
                  </details>
                ))}
              </div>
            </div>
          )}

          <div className="mt-2 rounded border border-border-soft bg-canvas">
            <div className="flex items-center gap-2 px-2 py-1.5">
              <button
                type="button"
                onClick={() => setShowPrompt((value) => !value)}
                className="flex min-w-0 flex-1 items-center gap-2 text-left text-[9px] text-ink-dim hover:text-ink"
              >
                <span className="font-medium">H3 视频提示词</span>
                {h3Prompt && <span className="font-mono text-ink-faint">{h3Prompt.text.length} 字符</span>}
                <span className="ml-auto">{showPrompt ? '收起' : '查看'}</span>
              </button>
              <button
                type="button"
                onClick={() => void compileH3()}
                disabled={h3Compiling || speechPreparing || duration === 0}
                className="shrink-0 rounded border border-border px-2 py-1 text-[8px] text-ink-dim transition hover:border-accent/40 hover:text-accent disabled:cursor-not-allowed disabled:opacity-45"
              >
                {h3Compiling || speechPreparing ? '编译中…' : h3Prompt ? '重新编译' : '编译提示词'}
              </button>
            </div>
            {showPrompt && (
              <pre className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words border-t border-border-soft p-2 font-mono text-[9px] leading-relaxed text-ink-dim">
              {speechPreparing ? '正在用人物克隆音色合成本段准确对白；完成后继续编译 H3 提示词…' : h3Compiling ? `智能体正在按漫剧老李 H3 规范编译并执行 H1~H15 门禁… ${h3CompileElapsed}s / 90s` : h3Prompt?.text ?? '尚未编译 H3 提示词。查看不会触发编译或视频生成，请点击右侧“编译提示词”。'}
              </pre>
            )}
            <details className="border-t border-border-soft px-2 py-1 text-[9px] text-ink-faint">
              <summary className="cursor-pointer">查看七段式中间稿</summary>
              <pre className="mt-1 max-h-44 overflow-y-auto whitespace-pre-wrap break-words font-mono leading-relaxed">{seg.plan.text}</pre>
            </details>
          </div>
        </section>

        <section className="min-w-0 max-w-full overflow-hidden rounded-lg border border-border-soft bg-surface/35 p-2.5 lg:col-span-2 xl:col-span-1">
          <div>
            <div className="mb-2 flex items-center gap-2">
              <span className="text-[10px] font-medium text-ink">关联资产</span>
              <span className="text-[9px] text-ink-faint">
                已确认 {settingAssetIds.length} 张设定图
                {pendingSettingAssets.length ? ` · 待确认 ${pendingSettingAssets.length} 张` : ''}
                {storyboardAssetId ? ' + 故事板' : ''}
                {continuityReference ? ' + 上段尾帧' : ''}
                {referenceVideoAssetId ? ' + 上段视频' : ''}
              </span>
            </div>
            {segmentSettingAssets.length > 0 ? (
              <div className="grid grid-cols-3 gap-1.5">
                {segmentSettingAssets.map((asset) => (
                  <div key={asset.asset_id} className={`overflow-hidden rounded border bg-surface/60 ${asset.confirmed ? 'border-border-soft' : 'border-warn/55'}`} title={`${asset.kind} · ${asset.label} · ${asset.anchor}`}>
                    {asset.thumb_url || asset.url ? (
                      <button
                        type="button"
                        onClick={() => setAssetPreview(asset)}
                        className="group relative block w-full overflow-hidden bg-black/30 text-left"
                        title={`查看${asset.label}大图`}
                      >
                        <img src={asset.thumb_url || asset.url || ''} alt={asset.label} className="aspect-[4/3] w-full max-w-full object-cover transition duration-200 group-hover:scale-[1.02]" />
                        <span className="absolute inset-0 flex items-center justify-center bg-black/0 text-[9px] text-transparent transition group-hover:bg-black/45 group-hover:text-white">
                          查看大图
                        </span>
                      </button>
                    ) : (
                      <div className="flex aspect-[4/3] items-center justify-center text-[9px] text-ink-faint">无图</div>
                    )}
                    <div className="px-1.5 py-1">
                      <p className="truncate text-[9px] text-ink">{asset.label}</p>
                      <div className="flex items-center gap-1">
                        <p className={`min-w-0 truncate text-[8px] ${asset.confirmed ? 'text-ink-faint' : 'text-warn'}`} title={asset.reason}>
                          {asset.kind} · {asset.reason}{asset.confirmed ? '' : ' · 待确认'}
                        </p>
                        {!asset.confirmed && (
                          <button
                            type="button"
                            className="ml-auto rounded border border-warn/45 px-1 py-0.5 text-[8px] text-warn hover:bg-warn/10 disabled:opacity-50"
                            disabled={Boolean(confirmingAssetId)}
                            onClick={() => void confirmSettingAsset(asset.asset_id)}
                          >
                            {confirmingAssetId === asset.asset_id ? '确认中…' : '确认使用'}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="rounded border border-dashed border-warn/40 bg-warn/5 px-2 py-3 text-center text-[9px] text-warn">本段还没有可用的角色 / 场景 / 道具设定图</div>
            )}
            {pendingSettingAssets.length > 0 && (
              <p className="mt-1.5 rounded border border-warn/30 bg-warn/5 px-2 py-1.5 text-[8px] leading-relaxed text-warn">
                待确认设定图已经关联到本段，但确认前不会投喂视频模型。请先预览图片，再点“确认使用”。
              </p>
            )}
            {missingSceneReferences.length > 0 && (
              <p className="mt-1.5 rounded border border-warn/30 bg-warn/5 px-2 py-1.5 text-[8px] leading-relaxed text-warn">
                缺少{missingSceneReferences.join('、')}设定图。当前段无法同时锁定整体拓扑和本场可执行区域，请回到剧本场次生成或上传后再提交视频。
              </p>
            )}
          </div>

          {speakingCharacters.length > 0 && (
            <div className="mt-3 min-w-0 overflow-hidden rounded-md border border-border-soft bg-canvas/70 p-2">
              <div className="mb-1.5 flex items-center gap-2">
                <span className="text-[10px] font-medium text-ink">人物音色 · 自动引用</span>
                <span className="text-[8px] text-ink-faint">先合成本段准确台词，再交给 H3</span>
                <span className={`ml-auto text-[8px] ${referenceAudioAssetIds.length === speakingCharacters.length ? 'text-ok' : 'text-warn'}`}>
                  已绑定 {referenceAudioAssetIds.length}/{speakingCharacters.length}
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {speakingCharacters.map((character) => {
                  const assignedId = voiceAssignments[character.anchor] || ''
                  const assignedAsset = voiceAssets.find((asset) => asset.id === assignedId)
                  const hasClone = Boolean(assignedAsset?.meta?.custom_voice_id)
                  return (
                    <span key={character.anchor} className={`rounded border px-2 py-1 text-[9px] ${assignedAsset ? 'border-ok/30 bg-ok/5 text-ok' : 'border-warn/35 bg-warn/5 text-warn'}`} title={assignedAsset?.name}>
                      {character.name} · {hasClone ? '克隆音色' : assignedAsset ? '参考音频' : '未配置'}
                    </span>
                  )
                })}
              </div>
              {speechPreparing && (
                <p className="mt-1.5 flex items-center gap-1.5 text-[8px] text-accent">
                  <span className="h-2.5 w-2.5 animate-spin rounded-full border border-accent border-t-transparent" />
                  正在用人物克隆音色合成本段准确对白…
                </p>
              )}
              {!speechPreparing && dialogueAudioAssetIds.length > 0 && (
                <p className="mt-1.5 text-[8px] text-ok">本段 {dialogueAudioAssetIds.length} 条人物对白音轨已就绪；重复生成会复用缓存。</p>
              )}
              {referenceAudioAssetIds.length < speakingCharacters.length && (
                <p className="mt-1.5 text-[8px] leading-relaxed text-warn">缺失音色请到“4 资产 → 设定总览 → 人物”配置；这里会自动带入，无需逐段选择。</p>
              )}
              {speakingCharacters.length > 3 && (
                <p className="mt-1.5 rounded border border-bad/35 bg-bad/5 px-1.5 py-1 text-[8px] text-bad">
                  本段有 {speakingCharacters.length} 个说话人；H3 最多接收 3 个参考音频，请重新拆分生成段。
                </p>
              )}
            </div>
          )}

          <div className="mt-3 overflow-hidden rounded-md border border-border-soft bg-canvas">
            <div className="border-b border-border-soft px-2 py-1.5">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-medium text-ink">生成视频</span>
                <span className="text-[9px] text-ink-faint">本段一次 H3 任务</span>
                {running && <span className="ml-auto text-[9px] text-accent">生成中 {task?.progress ?? 0}%</span>}
              </div>
              <div className="mt-1.5 grid grid-cols-2 gap-1">
                <button onClick={() => setFeedMode('refs')} className={`rounded px-1.5 py-1 text-[9px] transition-colors ${feedMode === 'refs' ? 'bg-accent/15 font-medium text-accent' : 'border border-border text-ink-dim hover:text-ink'}`}>资产 + 上一段成片</button>
                <button onClick={() => setFeedMode('frames')} className={`rounded px-1.5 py-1 text-[9px] transition-colors ${feedMode === 'frames' ? 'bg-accent/15 font-medium text-accent' : 'border border-border text-ink-dim hover:text-ink'}`}>首尾帧控构图</button>
              </div>
            </div>

            {feedMode === 'refs' ? (
              <div className="space-y-1.5 border-b border-border-soft px-2 py-1.5 text-[9px] leading-relaxed text-ink-faint">
                <p>
                  当前绑定 {feedArgs.referenceAssetIds.length} 张参考图、{feedArgs.referenceAudioAssetIds.length} 个人物音色。
                  {usableStoryboardAssetId ? ' 已包含本段故事板弱参考。' : storyboardConsistency.status === 'fail' ? ' 故事板与正式镜头存在冲突，已自动取消引用。' : storyboardAssetStale ? ' 旧故事板已过期并停用。' : storyboardAssetUnsafe ? ' 故事板未通过视频安全检查，仅作预演。' : ' 故事板图尚未生成。'}
                </p>
                {seg.segment_no > 1 && (
                  <label className="block rounded border border-border-soft bg-surface/45 p-1.5">
                    <span className="mb-1 flex items-center justify-between gap-2 text-[9px] font-medium text-ink-dim">
                      <span>承接上一段成片</span>
                      <span className={previousVideoOptions.length ? 'text-ok' : 'text-warn'}>
                        {previousVideoOptions.length ? '已识别' : `等待段 ${seg.segment_no - 1} 生成`}
                      </span>
                    </span>
                    <select
                      className="field-sm w-full min-w-0 text-[9px]"
                      value={referenceVideoAssetId}
                      disabled={previousVideoOptions.length === 0}
                      onChange={(event) => setReferenceVideoAssetId(event.target.value)}
                    >
                      <option value="">
                        {previousVideoOptions.length ? '不关联成片（改用真实尾帧）' : `请先生成第 ${seg.segment_no - 1} 段视频`}
                      </option>
                      {previousVideoOptions.map((item) => (
                        <option key={item.assetId} value={item.assetId}>
                          段 {item.segmentNo} 成片{item.immediate ? ' · 上一段 / 推荐' : ''}
                        </option>
                      ))}
                    </select>
                    <span className="mt-1 block text-[8px] leading-relaxed text-ink-faint">
                      H3 只继承所选视频结尾的动作阶段、运镜侧位、节奏和屏幕方向；人物与场景仍由设定图锁定。
                    </span>
                  </label>
                )}
                {seg.segment_no <= 1 ? (
                  <p className="text-ok">首段按入口状态、人物和场景设定建立空间。</p>
                ) : continuityLoading && !referenceVideoAssetId ? (
                  <p className="text-accent">正在检查上一段尾帧…</p>
                ) : continuityReference ? (
                  <div className="flex items-center gap-2 rounded border border-ok/35 bg-ok/5 p-1.5 text-ok">
                    {continuityReference.thumbUrl && (
                      <img
                        src={continuityReference.thumbUrl}
                        alt={`段${continuityReference.previousSegmentNo}尾帧`}
                        className="h-10 w-7 shrink-0 rounded object-cover"
                      />
                    )}
                    <span>
                      已自动绑定段{continuityReference.previousSegmentNo}真实尾帧，同时锁人物位置、朝向、视线、持物和场景几何。
                    </span>
                  </div>
                ) : referenceVideoAssetId ? (
                  <p className="rounded border border-ok/35 bg-ok/5 px-1.5 py-1 text-ok">
                    本段使用上一段成片承接末态；未额外绑定尾帧图。
                  </p>
                ) : (
                  <p className="rounded border border-warn/35 bg-warn/5 px-1.5 py-1 text-warn">
                    尚无上一段真实尾帧或成片；请先完成上一段视频。生成成功后这里会自动识别并默认关联。
                  </p>
                )}
                {referenceVideoAssetId && (
                  <p className="rounded border border-ok/35 bg-ok/5 px-1.5 py-1 text-ok">
                    已关联上一段成片作为 &lt;Video 1&gt; 连续性参考；新段从其末态继续，不重复上一段内容。
                  </p>
                )}
                {h3Prompt?.continuity?.entrance_mismatches_repaired?.length ? (
                  <p className="text-warn">
                    已用上一段出口修正入口字段：{h3Prompt.continuity.entrance_mismatches_repaired.join('、')}
                  </p>
                ) : null}
              </div>
            ) : (
              <div className="space-y-1.5 border-b border-border-soft p-2">
                <div className="flex items-center gap-1.5">
                  <select className="field-sm min-w-0 flex-1 text-[9px]" value={firstFrameAssetId} disabled={framesLoading} onChange={(event) => setFirstFrameAssetId(event.target.value)}>
                    <option value="">选择段首帧</option>
                    {frameAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                  </select>
                  <button className="flex min-w-[68px] items-center justify-center gap-1 rounded border border-border px-1.5 py-1 text-[9px] text-ink-dim hover:text-accent disabled:opacity-70" disabled={!seg || firstFrameBusy} onClick={() => generateFrame('first', Boolean(firstFrameTask?.asset_id))}>
                    {firstFrameBusy && <span className="h-2.5 w-2.5 animate-spin rounded-full border border-accent border-t-transparent" />}
                    {firstFrameBusy
                      ? `${gen.busy[`first-frame-${seg.id}`] && !isActive(firstFrameTask) ? '提交中' : generationStatusLabel(firstFrameTask)}${isActive(firstFrameTask) ? ` ${firstFrameTask?.progress ?? 0}%` : '…'}`
                      : firstFrameTask?.asset_id ? '重出首帧' : '生成首帧'}
                  </button>
                </div>
                <div className="flex items-center gap-1.5">
                  <select className="field-sm min-w-0 flex-1 text-[9px]" value={lastFrameAssetId} disabled={framesLoading} onChange={(event) => setLastFrameAssetId(event.target.value)}>
                    <option value="">选择段尾帧</option>
                    {frameAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                  </select>
                  <button className="flex min-w-[68px] items-center justify-center gap-1 rounded border border-border px-1.5 py-1 text-[9px] text-ink-dim hover:text-accent disabled:opacity-70" disabled={!seg || lastFrameBusy} onClick={() => generateFrame('last', Boolean(lastFrameTask?.asset_id))}>
                    {lastFrameBusy && <span className="h-2.5 w-2.5 animate-spin rounded-full border border-accent border-t-transparent" />}
                    {lastFrameBusy
                      ? `${gen.busy[`last-frame-${seg.id}`] && !isActive(lastFrameTask) ? '提交中' : generationStatusLabel(lastFrameTask)}${isActive(lastFrameTask) ? ` ${lastFrameTask?.progress ?? 0}%` : '…'}`
                      : lastFrameTask?.asset_id ? '重出尾帧' : '生成尾帧'}
                  </button>
                </div>
              </div>
            )}

            <div className="flex aspect-video items-center justify-center bg-black/35 p-2">
              {videoUrl ? (
                <video src={videoUrl} controls className="h-full w-full max-w-full rounded bg-black object-contain" />
              ) : running ? (
                <div className="text-center text-[10px] text-accent"><span className="mx-auto mb-2 block h-5 w-5 animate-spin rounded-full border-2 border-accent border-t-transparent" />正在生成本段视频… {task?.progress ?? 0}%</div>
              ) : (
                <div className="text-center text-[9px] leading-relaxed text-ink-faint"><p>本段视频还未生成</p><p className="mt-1">将按左侧故事板和中间镜头顺序生成</p></div>
              )}
            </div>

            {videoUrl && linkageRows.length > 0 && (
              <div className="border-t border-border-soft bg-canvas/60 p-2">
                <div className="flex items-center gap-2">
                  <div>
                    <p className="text-[9px] font-medium text-ink">成片切点验证</p>
                    <p className="text-[8px] text-ink-faint">提取每个计划切点前后 0.08s 画面</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void verifyShotCuts()}
                    disabled={cutPreviewBusy}
                    className="ml-auto inline-flex h-7 items-center gap-1.5 rounded bg-white/[0.06] px-2.5 text-[9px] text-ink-dim transition-colors hover:bg-white/[0.1] hover:text-ink disabled:opacity-50"
                  >
                    {cutPreviewBusy && <span className="h-2.5 w-2.5 animate-spin rounded-full border border-current border-t-transparent" />}
                    {cutPreviewBusy ? '正在抽取…' : cutPreviews.length ? '重新验证' : '验证镜头衔接'}
                  </button>
                </div>
                {cutPreviewError && <p className="mt-1.5 text-[8px] text-bad">{cutPreviewError}</p>}
                {cutPreviews.length > 0 && (
                  <div className="mt-2 space-y-2">
                    {cutPreviews.map((preview) => (
                      <div key={`${preview.fromShot}-${preview.toShot}`} className="overflow-hidden rounded border border-border-soft bg-surface/40">
                        <div className="flex items-center justify-between px-2 py-1 text-[8px]">
                          <span className="font-medium text-ink">镜 {preview.fromShot} → 镜 {preview.toShot}</span>
                          <span className="font-mono text-ink-faint">计划切点 {preview.cutAt.toFixed(2)}s</span>
                        </div>
                        <div className="grid grid-cols-2 gap-px bg-border-soft">
                          <figure className="bg-black/40 p-1">
                            <img src={preview.before} alt={`镜${preview.fromShot}切点前`} className="aspect-video w-full object-contain" />
                            <figcaption className="mt-1 text-center text-[8px] text-ink-faint">切点前 ·0.08s</figcaption>
                          </figure>
                          <figure className="bg-black/40 p-1">
                            <img src={preview.after} alt={`镜${preview.toShot}切点后`} className="aspect-video w-full object-contain" />
                            <figcaption className="mt-1 text-center text-[8px] text-ink-faint">切点后 +0.08s</figcaption>
                          </figure>
                        </div>
                        <p className="px-2 py-1.5 text-[8px] leading-relaxed text-ink-faint">
                          核对五项：动作相位是否接上、人物屏幕方向与轴线、视线、手位/道具状态、景别与机位变化。
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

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
                {speechPreparing && <span className="text-accent">合成人物对白音轨…</span>}
                {h3Compiling && <span className="text-accent">编译提示词 {h3CompileElapsed}s / 90s</span>}
                {task?.status === 'failed' && <span className="truncate text-bad" title={task.error_message ?? ''}>失败：{task.error_message ?? '未知原因'}</span>}
              </div>
              <button
                onClick={() => void submitVideo(Boolean(videoUrl))}
                disabled={
                  busy ||
                  running ||
                  speechPreparing ||
                  h3Compiling ||
                  duration === 0 ||
                  missingSceneReferences.length > 0 ||
                  feedArgs.referenceAudioAssetIds.length > 3 ||
                  (feedMode === 'frames' && !firstFrameAssetId && !lastFrameAssetId) ||
                  (feedMode === 'refs' &&
                    seg.segment_no > 1 &&
                    ((continuityLoading && !referenceVideoAssetId) ||
                      (!continuityReference && !referenceVideoAssetId)))
                }
                className={`group inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border px-3 text-[10px] font-medium transition-colors disabled:cursor-not-allowed disabled:border-border-soft disabled:bg-white/[0.02] disabled:text-ink-faint ${
                  videoUrl
                    ? 'border-border bg-white/[0.035] text-ink-dim hover:border-accent/40 hover:bg-accent/[0.06] hover:text-accent'
                    : 'border-accent/35 bg-accent/[0.12] text-accent hover:border-accent/55 hover:bg-accent/[0.18]'
                }`}
              >
                {(speechPreparing || h3Compiling || busy || running) ? (
                  <span className="h-3 w-3 animate-spin rounded-full border border-current border-t-transparent" />
                ) : (
                  <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 fill-none stroke-current" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                    {videoUrl ? (
                      <><path d="M13.2 5.8A5.5 5.5 0 1 0 13 10.7" /><path d="M13.2 2.8v3h-3" /></>
                    ) : (
                      <><rect x="2.5" y="3.5" width="8.5" height="9" rx="1" /><path d="m11 6.5 2.5-1.5v6L11 9.5z" /></>
                    )}
                  </svg>
                )}
                {speechPreparing
                  ? '正在合成人物对白…'
                  : h3Compiling
                    ? `编译中 ${h3CompileElapsed}s…`
                    : busy
                      ? '提交中…'
                      : running
                        ? '生成中…'
                        : missingSceneReferences.length > 0
                          ? '先补场景资产'
                          : videoUrl
                            ? '重新生成本段视频'
                            : '生成本段视频'}
              </button>
            </div>
          </div>
        </section>
      </div>

      {(seg.plan.issues.length > 0 || duration === 0) && (
        <div className="space-y-1 border-t border-border-soft p-2">
          {seg.plan.issues.map((issue, index) => (
            <div
              key={`${issue.rule}-${index}`}
              className={`max-w-full break-words rounded border px-2 py-1 text-[10px] ${
                issue.severity === 'fail'
                  ? 'border-bad/40 bg-bad/10 text-bad'
                  : issue.severity === 'warn'
                    ? 'border-warn/40 bg-warn/10 text-warn'
                    : 'border-border bg-surface text-ink-faint'
              }`}
            >
              <span className="font-mono">{issue.rule}</span> {issue.message}
            </div>
          ))}
          {duration === 0 && (
            <p className="max-w-full break-words text-[10px] text-warn">
              旧分镜段目标为 {seg.target_duration_s}s，不属于 H3 的 {DURATIONS.join('/')} 秒档位。请重新智能拆镜，系统不会静默改时长。
            </p>
          )}
        </div>
      )}
    </div>
    </>
  )
}
