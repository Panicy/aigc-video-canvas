/** 单个 H3 生成段的独立生产工作台。场景中的多个工作台按顺序直接展开。 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { api, ApiError } from '@/api/client'
import type { Asset, Scene, SceneVideoPlan, SeamReport } from '@/api/types'
import { generationStatusLabel, isActive } from '@/features/generation/useGeneration'
import type { useGeneration } from '@/features/generation/useGeneration'
import { subjectId } from '@/features/director/subjectImages'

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

type ContinuityReference = {
  assetId: string
  thumbUrl: string | null
  previousSegmentNo: number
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

function voiceAuditionPrompt(
  characterName: string,
  dialogue: string,
  duration: number,
): string {
  const safeName = characterName.replace(/[<>\r\n]/g, '').trim() || 'the character'
  const safeDialogue = dialogue.replace(/<\/?d>/gi, '').replace(/[\r\n]+/g, ' ').trim()
  return `subject_definitions:
<Subject 1> is ${safeName} in <Picture 1>. Preserve the same facial identity, age, hairstyle, body proportions and outfit. The picture is the only visual identity source.
summary:
[reference generation] Create a ${duration}-second clean voice-and-performance audition of <Subject 1>, using <Picture 1> for identity. This clip will be reviewed for acting and its speech audio may later be used as a voice reference.
retention_analysis:
<Subject 1> from <Picture 1> is fully_preserved. Add only restrained facial performance, natural breathing and lip movement. Do not add other people, captions, scene text or identity changes.
detailed_description:
[Shot 1] A stable medium close-up of <Subject 1> against a quiet neutral interior. The character takes a small breath, focuses just off camera, then delivers exactly one line with natural human timing: restrained at the start, emotionally responsive in the middle, and firm at the end. Keep micro-pauses, breath texture and precise lip sync; avoid announcer cadence, synthetic TTS rhythm, exaggerated mouth movement or theatrical posing. <Subject 1> (S1) says <d>[Chinese] ${safeDialogue}</d>. After the final word, hold a natural silent reaction until the end.
overall_soundscape:
Dry close-miked dialogue from (S1), clean room tone only, no other voices, no echo, no sound effects and no background noise. Prioritize a stable voiceprint, natural breath, articulation and emotional variation.
non_diegetic_music:
none`
}

async function extractVoiceWav(videoUrl: string, characterName: string): Promise<File> {
  const response = await fetch(videoUrl)
  if (!response.ok) throw new Error(`样片读取失败（${response.status}）`)
  const encoded = await response.arrayBuffer()
  const AudioContextClass = window.AudioContext
  const context = new AudioContextClass()
  try {
    const decoded = await context.decodeAudioData(encoded.slice(0))
    const sampleRate = decoded.sampleRate
    const frameCount = Math.min(decoded.length, Math.floor(sampleRate * 15))
    if (frameCount < sampleRate * 2) throw new Error('样片对白不足 2 秒，不能作为 H3 音色参考')
    const wav = new ArrayBuffer(44 + frameCount * 2)
    const view = new DataView(wav)
    const writeText = (offset: number, value: string) => {
      for (let index = 0; index < value.length; index += 1) {
        view.setUint8(offset + index, value.charCodeAt(index))
      }
    }
    writeText(0, 'RIFF')
    view.setUint32(4, 36 + frameCount * 2, true)
    writeText(8, 'WAVE')
    writeText(12, 'fmt ')
    view.setUint32(16, 16, true)
    view.setUint16(20, 1, true)
    view.setUint16(22, 1, true)
    view.setUint32(24, sampleRate, true)
    view.setUint32(28, sampleRate * 2, true)
    view.setUint16(32, 2, true)
    view.setUint16(34, 16, true)
    writeText(36, 'data')
    view.setUint32(40, frameCount * 2, true)
    const channels = Array.from(
      { length: decoded.numberOfChannels },
      (_, index) => decoded.getChannelData(index),
    )
    for (let frame = 0; frame < frameCount; frame += 1) {
      let sample = 0
      for (const channel of channels) sample += channel[frame] ?? 0
      sample = Math.max(-1, Math.min(1, sample / channels.length))
      view.setInt16(44 + frame * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true)
    }
    return new File([wav], `${characterName}音色样片.wav`, { type: 'audio/wav' })
  } finally {
    await context.close()
  }
}

export default function SceneSegmentWorkbench({
  projectId,
  scene,
  plan,
  seg,
  gen,
  voiceAssets,
  onVoiceAssetsChanged,
}: {
  projectId: string
  scene: Scene
  plan: SceneVideoPlan
  seg: SceneVideoPlan['segments'][number]
  gen: ReturnType<typeof useGeneration>
  voiceAssets: Asset[]
  onVoiceAssetsChanged: () => Promise<void>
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
  const [voiceBusy, setVoiceBusy] = useState<Record<string, boolean>>({})
  const [continuityLoading, setContinuityLoading] = useState(false)
  const [h3Prompt, setH3Prompt] = useState<H3PromptResult | null>(null)
  const [h3Compiling, setH3Compiling] = useState(false)
  const [h3CompileElapsed, setH3CompileElapsed] = useState(0)
  const h3CompilingRef = useRef(false)
  const [feedMode, setFeedMode] = useState<'refs' | 'frames'>('refs')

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

  const voiceSampleLines = useMemo(() => {
    const lines: Record<string, string> = {}
    for (const character of speakingCharacters) {
      const escapedName = character.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      const candidates = seg.shots
        .filter((shot) => {
          if (!shot.dialogue?.trim()) return false
          const anchor = shot.anchor_character || ''
          return (
            anchor === character.anchor ||
            anchor === character.name ||
            anchor.includes(character.name) ||
            shot.dialogue.startsWith(`${character.name}：`) ||
            shot.dialogue.startsWith(`${character.name}:`)
          )
        })
        .map((shot) =>
          shot.dialogue
            .trim()
            .replace(new RegExp(`^${escapedName}\\s*[:：]\\s*`), '')
            .replace(/^[“\"']|[”\"']$/g, '')
            .trim(),
        )
        .filter(Boolean)
        .sort((left, right) => Math.abs(left.length - 16) - Math.abs(right.length - 16))
      lines[character.anchor] = candidates[0] || '我知道了。我们现在开始。'
    }
    return lines
  }, [seg.shots, speakingCharacters])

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

  const clearCharacterVoiceBindings = async (
    character: SceneVideoPlan['subjects']['characters'][number],
    keepAssetId = '',
  ) => {
    const sid = subjectId('character', character.name)
    const bound = voiceAssets.filter(
      (asset) =>
        asset.id !== keepAssetId &&
        asset.role === 'voice' &&
        (asset.target_id === sid || asset.anchor_code === character.anchor),
    )
    for (const asset of bound) {
      await api.patch(`/assets/${asset.id}/target`, {
        target_kind: '',
        target_id: '',
        role: 'voice',
        anchor_code: '',
      })
    }
  }

  const bindVoice = async (
    character: SceneVideoPlan['subjects']['characters'][number],
    assetId: string,
  ) => {
    setVoiceBusy((previous) => ({ ...previous, [character.anchor]: true }))
    setError(null)
    try {
      await clearCharacterVoiceBindings(character, assetId)
      if (assetId) {
        await api.patch(`/assets/${assetId}/target`, {
          target_kind: 'character_voice',
          target_id: subjectId('character', character.name),
          role: 'voice',
          anchor_code: character.anchor,
        })
      }
      await onVoiceAssetsChanged()
    } catch (bindError) {
      setError(errorText(bindError, `${character.name}音色绑定失败`))
    } finally {
      setVoiceBusy((previous) => ({ ...previous, [character.anchor]: false }))
    }
  }

  const uploadVoice = async (
    character: SceneVideoPlan['subjects']['characters'][number],
    file: File | undefined,
  ) => {
    if (!file) return
    setVoiceBusy((previous) => ({ ...previous, [character.anchor]: true }))
    setError(null)
    try {
      await clearCharacterVoiceBindings(character)
      const form = new FormData()
      form.append('file', file)
      form.append('role', 'voice')
      form.append('name', `${character.name}音色 · ${file.name}`)
      form.append('anchor_code', character.anchor)
      form.append('target_kind', 'character_voice')
      form.append('target_id', subjectId('character', character.name))
      await api.upload<Asset>(`/projects/${projectId}/assets/upload`, form)
      await onVoiceAssetsChanged()
    } catch (uploadError) {
      setError(errorText(uploadError, `${character.name}音色上传失败`))
    } finally {
      setVoiceBusy((previous) => ({ ...previous, [character.anchor]: false }))
    }
  }

  const generateVoiceAudition = async (
    character: SceneVideoPlan['subjects']['characters'][number],
    force = false,
  ) => {
    const visual = segmentSettingAssets.find(
      (asset) => asset.kind === '人物' && asset.anchor === character.anchor,
    )
    if (!visual?.asset_id) {
      setError(`${character.name}还没有角色设定图，无法生成音色样片`)
      return
    }
    const supportedDurations = gen.currentVideoModel?.durations ?? []
    const auditionDuration = supportedDurations.includes(8)
      ? 8
      : supportedDurations.find((value) => value >= 6 && value <= 10) ?? supportedDurations[0] ?? 8
    const supportedResolutions = gen.currentVideoModel?.resolutions ?? []
    const auditionResolution = supportedResolutions.includes('480P')
      ? '480P'
      : supportedResolutions[0] || '480P'
    const sid = subjectId('character', character.name)
    const ok = await gen.submitVideo(
      {
        prompt: voiceAuditionPrompt(
          character.name,
          voiceSampleLines[character.anchor],
          auditionDuration,
        ),
        targetKind: 'voice_audition',
        targetId: sid,
        resolution: auditionResolution,
        duration: auditionDuration,
        ratio: '9:16',
        referenceAssetIds: [visual.asset_id],
        force,
      },
      `voice-audition-${sid}`,
    )
    if (!ok) setError(`${character.name}音色样片提交失败，请查看运行日志`)
  }

  const adoptVoiceAudition = async (
    character: SceneVideoPlan['subjects']['characters'][number],
    videoUrl: string,
  ) => {
    setVoiceBusy((previous) => ({ ...previous, [character.anchor]: true }))
    setError(null)
    try {
      const file = await extractVoiceWav(videoUrl, character.name)
      await clearCharacterVoiceBindings(character)
      const form = new FormData()
      form.append('file', file)
      form.append('role', 'voice')
      form.append('name', `${character.name}音色 · 人物样片`)
      form.append('anchor_code', character.anchor)
      form.append('target_kind', 'character_voice')
      form.append('target_id', subjectId('character', character.name))
      await api.upload<Asset>(`/projects/${projectId}/assets/upload`, form)
      await onVoiceAssetsChanged()
    } catch (adoptError) {
      setError(errorText(adoptError, `${character.name}样片音轨提取失败`))
    } finally {
      setVoiceBusy((previous) => ({ ...previous, [character.anchor]: false }))
    }
  }

  const referenceAudioAssetIds = useMemo(
    () =>
      [...new Set(speakingCharacters.map((character) => voiceAssignments[character.anchor]).filter(Boolean))],
    [speakingCharacters, voiceAssignments],
  )

  /** 视频参考图：上一段真实尾帧优先，再补故事板和设定图；H3 总计最多 9 张图。 */
  const referenceAssetIds = useMemo(
    () =>
      [
        ...new Set([
          ...(continuityReference?.assetId ? [continuityReference.assetId] : []),
          ...(storyboardAssetId ? [storyboardAssetId] : []),
          ...settingAssetIds,
        ]),
      ].slice(0, 9),
    [continuityReference?.assetId, storyboardAssetId, settingAssetIds],
  )

  /** 只列出当前段之前已经生成的视频；默认选择紧邻上一段。 */
  const previousVideoOptions = useMemo(
    () =>
      plan.segments
        .filter(
          (item) => item.segment_no === seg.segment_no - 1 && item.render_asset_id,
        )
        .map((item) => ({
          assetId: item.render_asset_id as string,
          segmentNo: item.segment_no,
          immediate: item.segment_no === seg.segment_no - 1,
        })),
    [plan.segments, seg.segment_no],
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
      Math.min(9, 12 - referenceVideoAssetIds.length - referenceAudioAssetIds.length),
    )
    return {
      firstFrameAssetId: undefined,
      lastFrameAssetId: undefined,
      referenceAssetIds: referenceAssetIds.slice(0, maxReferenceImages),
      referenceVideoAssetIds,
      referenceAudioAssetIds,
    }
  }, [feedMode, firstFrameAssetId, lastFrameAssetId, referenceAssetIds, referenceVideoAssetId, referenceAudioAssetIds])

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
    setH3Compiling(true)
    setError(null)
    try {
      const result = await api.post<H3PromptResult>(`/segments/${seg.id}/h3-prompt`, {
        first_frame_asset_id: feedArgs.firstFrameAssetId,
        last_frame_asset_id: feedArgs.lastFrameAssetId,
        reference_asset_ids: feedArgs.referenceAssetIds,
        reference_video_asset_ids: feedArgs.referenceVideoAssetIds,
        reference_audio_asset_ids: feedArgs.referenceAudioAssetIds,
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
        referenceVideoAssetIds: feedArgs.referenceVideoAssetIds,
        referenceAudioAssetIds: feedArgs.referenceAudioAssetIds,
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

  return (
    <>
      {error && (
        <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/65 p-4 backdrop-blur-[2px]" onClick={() => setError(null)}>
          <div role="dialog" aria-modal="true" className="w-full max-w-md rounded-xl border border-bad/45 bg-surface p-4 shadow-2xl" onClick={(event) => event.stopPropagation()}>
            <h3 className="text-sm font-semibold text-ink">操作未完成</h3>
            <p className="mt-2 whitespace-pre-line text-[12px] leading-relaxed text-ink-dim">{error}</p>
            <div className="mt-4 flex justify-end"><button className="btn-primary px-4 py-1.5 text-[12px]" onClick={() => setError(null)}>知道了</button></div>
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
          </div>

          {seg.storyboard ? (
            <>
              <div className="relative flex min-h-56 items-center justify-center overflow-hidden rounded-md border border-border-soft bg-black/25">
                {storyboardUrl ? (
                  <img src={storyboardUrl} alt={`第${seg.segment_no}段故事板`} className="max-h-[420px] w-full max-w-full object-contain" />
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
              <div className="mt-2 flex min-w-0 flex-wrap gap-1.5">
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

        <section className="min-w-0 max-w-full overflow-hidden rounded-lg border border-border-soft bg-surface/35 p-2.5">
          <div className="mb-2 flex items-center gap-2">
            <span className="text-[10px] font-medium text-ink">分镜提示词</span>
            <span className="text-[9px] text-ink-faint">{seg.shots.length} 镜 · 按顺序合并成一份 H3 提示词</span>
          </div>
          <div className="space-y-1.5">
            {seg.shots.map((shot) => (
              <article key={`${seg.id}-${shot.shot_no}`} className="min-w-0 max-w-full overflow-hidden rounded-md border border-border-soft bg-surface/55 p-2">
                <div className="flex flex-wrap items-center gap-1.5 text-[9px]">
                  <span className="font-medium text-accent">镜 {shot.shot_no}</span>
                  <span className="rounded bg-canvas px-1 py-0.5 font-mono text-ink-dim">{shot.duration_s}s</span>
                  <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.shot_size}</span>
                  <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.camera_view}</span>
                  <span className="rounded bg-canvas px-1 py-0.5 text-ink-faint">{shot.camera_move}</span>
                </div>
                {shot.narrative_function && <p className="mt-1 text-[9px] text-ink-faint">职责：{shot.narrative_function}</p>}
                {shot.action && <p className="mt-1 break-words text-[10px] leading-relaxed text-ink-dim">{shot.action}</p>}
                {shot.dialogue && <p className="mt-1 break-words border-l-2 border-accent/45 pl-2 text-[10px] leading-relaxed text-ink">{shot.dialogue}</p>}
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

        <section className="min-w-0 max-w-full overflow-hidden rounded-lg border border-border-soft bg-surface/35 p-2.5 lg:col-span-2 xl:col-span-1">
          <div>
            <div className="mb-2 flex items-center gap-2">
              <span className="text-[10px] font-medium text-ink">关联资产</span>
              <span className="text-[9px] text-ink-faint">
                本段使用 {segmentSettingAssets.length} 张设定图
                {storyboardAssetId ? ' + 故事板' : ''}
                {continuityReference ? ' + 上段尾帧' : ''}
                {referenceVideoAssetId ? ' + 上段视频' : ''}
              </span>
            </div>
            {segmentSettingAssets.length > 0 ? (
              <div className="grid grid-cols-3 gap-1.5">
                {segmentSettingAssets.map((asset) => (
                  <div key={asset.asset_id} className="overflow-hidden rounded border border-border-soft bg-surface/60" title={`${asset.kind} · ${asset.label} · ${asset.anchor}`}>
                    {asset.thumb_url || asset.url ? (
                    <img src={asset.thumb_url || asset.url || ''} alt={asset.label} className="aspect-[4/3] w-full max-w-full object-cover" />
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

          {speakingCharacters.length > 0 && (
            <div className="mt-3 min-w-0 overflow-hidden rounded-md border border-border-soft bg-canvas/70 p-2">
              <div className="mb-1.5 flex items-center gap-2">
                <span className="text-[10px] font-medium text-ink">人物音色</span>
                <span className="text-[8px] text-ink-faint">按角色固定，后续有台词的生成段自动复用</span>
                <span className={`ml-auto text-[8px] ${referenceAudioAssetIds.length === speakingCharacters.length ? 'text-ok' : 'text-warn'}`}>
                  已绑定 {referenceAudioAssetIds.length}/{speakingCharacters.length}
                </span>
              </div>
              <div className="space-y-1.5">
                {speakingCharacters.map((character) => {
                  const sid = subjectId('character', character.name)
                  const assignedId = voiceAssignments[character.anchor] || ''
                  const assignedAsset = voiceAssets.find((asset) => asset.id === assignedId)
                  const visualAsset = segmentSettingAssets.find(
                    (asset) => asset.kind === '人物' && asset.anchor === character.anchor,
                  )
                  const auditionTask = gen.tasks.find(
                    (item) =>
                      item.kind === 'video' &&
                      item.target_kind === 'voice_audition' &&
                      item.target_id === sid,
                  )
                  const auditionRunning = isActive(auditionTask)
                  const auditionSubmitting = !!gen.busy[`voice-audition-${sid}`]
                  const auditionUrl = auditionTask?.status === 'succeeded'
                    ? auditionTask.asset_url
                    : null
                  return (
                    <div key={character.anchor} className="min-w-0 rounded border border-border-soft bg-surface/45 p-1.5">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="w-14 shrink-0 truncate text-[9px] font-medium text-ink" title={character.name}>{character.name}</span>
                        <select
                          className="field-sm min-w-0 flex-1 text-[8px]"
                          value={assignedId}
                          disabled={voiceBusy[character.anchor]}
                          onChange={(event) => void bindVoice(character, event.target.value)}
                        >
                          <option value="">未绑定音色</option>
                          {voiceAssets.map((asset) => (
                            <option key={asset.id} value={asset.id}>{asset.name}</option>
                          ))}
                        </select>
                        <label className="shrink-0 cursor-pointer rounded border border-border px-1.5 py-1 text-[8px] text-ink-dim hover:text-accent">
                          {voiceBusy[character.anchor] ? '处理中…' : '上传样本'}
                          <input
                            type="file"
                            accept="audio/mpeg,audio/wav,audio/mp4,.mp3,.wav,.m4a"
                            className="hidden"
                            disabled={voiceBusy[character.anchor]}
                            onChange={(event) => {
                              void uploadVoice(character, event.target.files?.[0])
                              event.currentTarget.value = ''
                            }}
                          />
                        </label>
                      </div>
                      {assignedAsset?.url ? (
                        <audio src={assignedAsset.url} controls preload="metadata" className="mt-1 h-7 w-full max-w-full" />
                      ) : (
                        <p className="mt-1 text-[8px] text-warn">建议上传 5–20 秒、单人、无配乐和环境噪声的清晰对白。</p>
                      )}
                      <div className="mt-1.5 border-t border-border-soft pt-1.5">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span className="shrink-0 text-[8px] font-medium text-ink-dim">人物音色样片</span>
                          <span className="min-w-0 flex-1 truncate text-[8px] text-ink-faint" title={voiceSampleLines[character.anchor]}>
                            台词：{voiceSampleLines[character.anchor]}
                          </span>
                        </div>
                        {auditionUrl && (
                          <video
                            src={auditionUrl}
                            controls
                            preload="metadata"
                            className="mt-1.5 max-h-44 w-full max-w-full rounded bg-black object-contain"
                          />
                        )}
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            className="flex items-center gap-1 rounded border border-border px-1.5 py-1 text-[8px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
                            disabled={!visualAsset?.asset_id || auditionRunning || auditionSubmitting}
                            onClick={() => void generateVoiceAudition(character, Boolean(auditionTask))}
                            title={
                              visualAsset?.asset_id
                                ? '用角色设定图和当前台词生成 8 秒带表演样片'
                                : '先生成并绑定角色设定图'
                            }
                          >
                            {(auditionRunning || auditionSubmitting) && (
                              <span className="h-2.5 w-2.5 animate-spin rounded-full border border-accent border-t-transparent" />
                            )}
                            {auditionSubmitting && !auditionRunning
                              ? '样片提交中…'
                              : auditionRunning
                                ? `${generationStatusLabel(auditionTask)} ${auditionTask?.progress ?? 0}%`
                                : auditionUrl
                                  ? '重新生成样片'
                                  : '生成 8 秒样片'}
                          </button>
                          {auditionUrl && (
                            <button
                              type="button"
                              className="rounded bg-accent/15 px-1.5 py-1 text-[8px] font-medium text-accent hover:bg-accent/25 disabled:opacity-50"
                              disabled={voiceBusy[character.anchor]}
                              onClick={() => void adoptVoiceAudition(character, auditionUrl)}
                              title="从样片提取单声道 WAV，并绑定为这个角色的 H3 参考音色"
                            >
                              {voiceBusy[character.anchor] ? '提取音轨中…' : '采用此音色'}
                            </button>
                          )}
                          {!visualAsset?.asset_id && (
                            <span className="text-[8px] text-warn">缺角色设定图</span>
                          )}
                          {auditionTask?.status === 'failed' && (
                            <span className="text-[8px] text-bad" title={auditionTask.error_message || ''}>样片失败</span>
                          )}
                        </div>
                        <p className="mt-1 text-[8px] leading-relaxed text-ink-faint">
                          先看表演并试听；确认后再提取音轨，不会自动覆盖现有音色。
                        </p>
                      </div>
                    </div>
                  )
                })}
              </div>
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
                <button onClick={() => setFeedMode('refs')} className={`rounded px-1.5 py-1 text-[9px] transition-colors ${feedMode === 'refs' ? 'bg-accent/15 font-medium text-accent' : 'border border-border text-ink-dim hover:text-ink'}`}>统一资产 + 段缝</button>
                <button onClick={() => setFeedMode('frames')} className={`rounded px-1.5 py-1 text-[9px] transition-colors ${feedMode === 'frames' ? 'bg-accent/15 font-medium text-accent' : 'border border-border text-ink-dim hover:text-ink'}`}>首尾帧控构图</button>
              </div>
            </div>

            {feedMode === 'refs' ? (
              <div className="space-y-1.5 border-b border-border-soft px-2 py-1.5 text-[9px] leading-relaxed text-ink-faint">
                <p>
                  当前绑定 {feedArgs.referenceAssetIds.length} 张参考图、{feedArgs.referenceAudioAssetIds.length} 个人物音色。
                  {storyboardAssetId ? ' 已包含本段故事板。' : storyboardAssetStale ? ' 旧故事板已过期并停用。' : storyboardAssetUnsafe ? ' 故事板未通过视频安全检查，仅作预演。' : ' 故事板图尚未生成。'}
                </p>
                {seg.segment_no > 1 && (
                  <label className="block rounded border border-border-soft bg-surface/45 p-1.5">
                    <span className="mb-1 block text-[9px] font-medium text-ink-dim">关联上一段视频</span>
                    <select
                      className="field-sm w-full min-w-0 text-[9px]"
                      value={referenceVideoAssetId}
                      onChange={(event) => setReferenceVideoAssetId(event.target.value)}
                    >
                      <option value="">不关联视频（使用真实尾帧）</option>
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
                    尚无上一段真实尾帧；系统会继承出口状态文字，但精确站位仍可能漂移。请在下方“段缝衔接”抽取尾帧后再生成本段。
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
                disabled={
                  busy ||
                  running ||
                  h3Compiling ||
                  duration === 0 ||
                  feedArgs.referenceAudioAssetIds.length > 3 ||
                  (feedMode === 'frames' && !firstFrameAssetId && !lastFrameAssetId) ||
                  (feedMode === 'refs' &&
                    seg.segment_no > 1 &&
                    ((continuityLoading && !referenceVideoAssetId) ||
                      (!continuityReference && !referenceVideoAssetId)))
                }
                className="btn-primary w-full py-1.5 text-[10px] disabled:opacity-50"
              >
                {h3Compiling ? `编译中 ${h3CompileElapsed}s…` : busy ? '提交中…' : running ? '生成中…' : videoUrl ? '重新生成本段视频' : '生成本段视频'}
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
