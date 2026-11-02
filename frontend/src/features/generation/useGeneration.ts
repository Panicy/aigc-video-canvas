/**
 * 出图状态管理：提交任务 + 轮询 + 模型目录。
 *
 * 用轮询而不是 SSE：出图是秒级到分钟级的事，1.5s 一次足够，
 * 且轮询天然扛断线重连，不用维护长连接的生命周期。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type {
  GenerationStatus,
  GenerationTask,
  ImageModel,
  ModelCatalog,
  Scene,
  Segment,
  Shot,
} from '@/api/types'
import { notifyBalanceChanged } from '@/features/billing/useBalance'
import {
  BRAIN_MODEL_CHANGED_EVENT,
  readBrainModelPreference,
  saveBrainModelPreference,
  type BrainModelChangedDetail,
} from '@/features/generation/brainModelPreference'

const ACTIVE: GenerationStatus[] = ['queued', 'submitted', 'running']

export function isActive(t?: GenerationTask | null): boolean {
  return !!t && ACTIVE.includes(t.status)
}

export function generationStatusLabel(t?: GenerationTask | null): string {
  if (!t) return '提交中'
  if (t.status === 'queued') return '排队中'
  if (t.status === 'submitted') return '已提交'
  if (t.status === 'running') return '生成中'
  return '处理中'
}

/** 把结构化镜头拼成画面提示词 —— 机位三要素是主体，不是修饰。 */
export function shotPrompt(shot: Shot, scene?: Scene, seg?: Segment): string {
  const parts: string[] = []
  parts.push(`${shot.shot_size}，${shot.camera_view}，${shot.camera_move}`)

  const act = (shot.action || shot.dialogue || '').trim()
  if (act) parts.push(act)
  if (shot.anchor_character) parts.push(`主体：${shot.anchor_character}`)

  if (scene) {
    const loc = [scene.location, scene.time_of_day, scene.int_ext].filter(Boolean).join('·')
    if (loc) parts.push(`场景：${loc}`)
  }
  if (shot.light) parts.push(`光影：${shot.light}`)
  if (shot.tone) parts.push(`情绪：${shot.tone}`)
  if (seg?.ratio) parts.push(`${seg.ratio} 竖屏构图`)

  parts.push('写实电影质感，无字幕、无水印')
  return parts.filter(Boolean).join('。')
}

export function useGeneration(projectId: string) {
  const [tasks, setTasks] = useState<GenerationTask[]>([])
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null)
  const [model, setModel] = useState<string>('')
  const [videoModel, setVideoModel] = useState<string>('')
  const [llmModel, setLlmModelState] = useState<string>('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<Record<string, boolean>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const refresh = useCallback(async () => {
    try {
      const data = await api.get<{ items: GenerationTask[] }>(
        `/generations?project_id=${projectId}&limit=80`,
      )
      if (mounted.current) setTasks(data.items)
    } catch {
      /* 轮询失败静默重试，不打断用户 */
    }
  }, [projectId])

  useEffect(() => {
    void refresh()
    void api
      .get<ModelCatalog>('/models')
      .then((m) => {
        if (!mounted.current) return
        setCatalog(m)
        const providerReady = Object.fromEntries(
          m.providers.map((p) => [p.provider, p.configured && p.enabled]),
        )
        // 没配 key 时默认落到 mock —— 否则第一次点出图必然 503，体验很差
        const realReady = m.providers.find((p) => p.provider === 'xibapi')?.configured === true
        const pool = realReady
          ? m.catalog.image.filter((x) => x.provider !== 'mock')
          : m.catalog.image.filter((x) => x.provider === 'mock')
        const preferred =
          pool.find((x) => x.model === m.catalog.default_model) ?? pool[0] ?? m.catalog.image[0]
        setModel((cur) => cur || preferred?.model || '')
        setVideoModel((cur) => cur || m.catalog.default_video_model || m.catalog.video?.[0]?.model || '')
        const availableLlm = m.catalog.llm.filter((item) => providerReady[item.provider])
        const savedLlm = readBrainModelPreference(projectId)
        setLlmModelState((cur) => {
          const requested = cur || savedLlm
          if (requested && availableLlm.some((item) => item.model === requested)) return requested
          const preferred = availableLlm.find((item) => item.model === m.catalog.default_llm_model)
          return preferred?.model || availableLlm[0]?.model || m.catalog.default_llm_model || ''
        })
      })
      .catch(() => setError('模型目录加载失败'))
  }, [projectId, refresh])

  const setLlmModel = useCallback(
    (nextModel: string) => {
      setLlmModelState(nextModel)
      saveBrainModelPreference(projectId, nextModel, 'generation')
    },
    [projectId],
  )

  useEffect(() => {
    const syncAgentSelection = (raw: Event) => {
      const detail = (raw as CustomEvent<BrainModelChangedDetail>).detail
      if (detail?.projectId === projectId && detail.source === 'agent') {
        setLlmModelState(detail.model)
      }
    }
    window.addEventListener(BRAIN_MODEL_CHANGED_EVENT, syncAgentSelection)
    return () => window.removeEventListener(BRAIN_MODEL_CHANGED_EVENT, syncAgentSelection)
  }, [projectId])

  const hasActive = useMemo(() => tasks.some(isActive), [tasks])

  // 最后一笔任务落地时余额会变（结算退差额），刷新顶栏
  const wasActive = useRef(false)
  useEffect(() => {
    if (wasActive.current && !hasActive) notifyBalanceChanged()
    wasActive.current = hasActive
  }, [hasActive])

  useEffect(() => {
    if (!hasActive) return
    const timer = window.setTimeout(() => void refresh(), 1500)
    return () => window.clearTimeout(timer)
  }, [hasActive, tasks, refresh])

  /** target_id → 最新一条任务（列表按时间倒序，取第一条） */
  const byTarget = useMemo(() => {
    const map: Record<string, GenerationTask> = {}
    for (const t of tasks) {
      if (!t.target_id) continue
      map[t.target_id] ??= t
    }
    return map
  }, [tasks])

  const models: ImageModel[] = useMemo(() => catalog?.catalog.image ?? [], [catalog])
  const videoModels = useMemo(() => catalog?.catalog.video ?? [], [catalog])
  const llmModels = useMemo(
    () => (catalog?.catalog.llm ?? []) as { provider: string; model: string; label: string; note: string }[],
    [catalog],
  )
  const currentModel = models.find((m) => m.model === model)
  const currentVideoModel = videoModels.find((m) => m.model === videoModel)
  const configured = useMemo(
    () =>
      Object.fromEntries(
        (catalog?.providers ?? []).map((p) => [p.provider, p.configured && p.enabled]),
      ),
    [catalog],
  )

  const submit = useCallback(
    async (
      opts: {
        prompt: string
        targetKind: string
        targetId?: string
        aspectRatio?: string
        referenceAssetIds?: string[]
        force?: boolean
        modelName?: string
      },
      key: string,
    ): Promise<GenerationTask | null> => {
      setBusy((b) => ({ ...b, [key]: true }))
      setError(null)
      try {
        const task = await api.post<GenerationTask>(`/projects/${projectId}/generations/image`, {
          prompt: opts.prompt,
          model: opts.modelName || model,
          aspect_ratio: opts.aspectRatio || '9:16',
          target_kind: opts.targetKind,
          target_id: opts.targetId,
          reference_asset_ids: opts.referenceAssetIds ?? [],
          force: opts.force ?? false,
        })
        // 先把服务端刚返回的任务放进本地列表。否则在下一次列表轮询回来前，
        // busy 一清空，卡片会短暂恢复成「出图」或旧图，看起来像没有加载状态。
        if (mounted.current) {
          setTasks((previous) => [task, ...previous.filter((item) => item.id !== task.id)])
        }
        setErrors((prev) => {
          if (!(key in prev)) return prev
          const next = { ...prev }
          delete next[key]
          return next
        })
        await refresh()
        notifyBalanceChanged()
        return task
      } catch (e) {
        const msg =
          e instanceof ApiError
            ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}`
            : '提交失败，请重试'
        setError(msg)
        setErrors((prev) => ({ ...prev, [key]: msg }))
        return null
      } finally {
        setBusy((b) => {
          const next = { ...b }
          delete next[key]
          return next
        })
      }
    },
    [projectId, model, refresh],
  )

  const submitVideo = useCallback(
    async (
      opts: {
        prompt: string
        segmentId?: string
        targetKind?: string
        targetId?: string
        resolution: string
        duration: number
        ratio: string
        firstFrameAssetId?: string | null
        lastFrameAssetId?: string | null
        /** 参考图（角色/场景/道具设定图），走图生图 */
        referenceAssetIds?: string[]
        /** H3 参考视频，用于承接上一生成段的末态、运镜和节奏 */
        referenceVideoAssetIds?: string[]
        /** 角色音色样本；H3 每段最多 3 个 */
        referenceAudioAssetIds?: string[]
        force?: boolean
        modelName?: string
      },
      key: string,
    ) => {
      setBusy((b) => ({ ...b, [key]: true }))
      setError(null)
      try {
        const task = await api.post<GenerationTask>(`/projects/${projectId}/generations/video`, {
          prompt: opts.prompt,
          model: opts.modelName || videoModel,
          resolution: opts.resolution,
          duration: opts.duration,
          ratio: opts.ratio,
          segment_id: opts.segmentId,
          target_kind: opts.targetKind,
          target_id: opts.targetId,
          first_frame_asset_id: opts.firstFrameAssetId || undefined,
          last_frame_asset_id: opts.lastFrameAssetId || undefined,
          reference_asset_ids: opts.referenceAssetIds ?? [],
          reference_video_asset_ids: opts.referenceVideoAssetIds ?? [],
          reference_audio_asset_ids: opts.referenceAudioAssetIds ?? [],
          force: opts.force ?? false,
        })
        if (mounted.current) {
          setTasks((previous) => [task, ...previous.filter((item) => item.id !== task.id)])
        }
        await refresh()
        notifyBalanceChanged()
        return true
      } catch (e) {
        const msg =
          e instanceof ApiError
            ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}`
            : '提交失败，请重试'
        setError(msg)
        return false
      } finally {
        setBusy((b) => {
          const next = { ...b }
          delete next[key]
          return next
        })
      }
    },
    [projectId, videoModel, refresh],
  )

  return {
    tasks,
    byTarget,
    models,
    model,
    setModel,
    currentModel,
    videoModels,
    videoModel,
    setVideoModel,
    currentVideoModel,
    llmModels,
    llmModel,
    setLlmModel,
    configured,
    loading: !catalog,
    error,
    setError,
    errors,
    busy,
    submit,
    submitVideo,
    refresh,
  }
}
