/** 场景视频生产：场景内所有 H3 生成段按顺序完整展开。 */
import { useCallback, useEffect, useState } from 'react'
import { api, ApiError } from '@/api/client'
import type { Asset, Scene, SceneVideoPlan } from '@/api/types'
import SceneSegmentWorkbench from '@/features/director/SceneSegmentWorkbench'
import SeamPanel from '@/features/director/SeamPanel'
import type { useGeneration } from '@/features/generation/useGeneration'

function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return `${error.message}${error.hint ? `\n${error.hint}` : ''}`
  return error instanceof Error ? error.message : fallback
}

export default function SceneVideoBlock({ projectId, scene, gen, onPlanChanged }: {
  projectId: string
  scene: Scene
  gen: ReturnType<typeof useGeneration>
  onPlanChanged?: () => void
}) {
  const sceneId = scene.id
  const [open, setOpen] = useState(false)
  const [plan, setPlan] = useState<SceneVideoPlan | null>(null)
  const [voiceAssets, setVoiceAssets] = useState<Asset[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [nextPlan, voices] = await Promise.all([
        api.post<SceneVideoPlan>(`/scenes/${sceneId}/video-plan`),
        api.get<{ items: Asset[] }>(`/projects/${projectId}/assets?kind=audio&limit=200`),
      ])
      setPlan(nextPlan)
      setVoiceAssets(voices.items)
    } catch (loadError) {
      setError(errorText(loadError, '方案加载失败'))
    } finally {
      setLoading(false)
    }
  }, [projectId, sceneId])

  const reloadVoiceAssets = useCallback(async () => {
    const result = await api.get<{ items: Asset[] }>(
      `/projects/${projectId}/assets?kind=audio&limit=200`,
    )
    setVoiceAssets(result.items)
  }, [projectId])

  useEffect(() => {
    if (open) void load()
  }, [open, load])

  const autoStoryboard = async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await api.post<{ agent_session_id?: string }>(`/scenes/${sceneId}/auto-storyboard`, {
        force: Boolean(plan?.segments.length),
      })
      if (result.agent_session_id) {
        window.dispatchEvent(new CustomEvent('aidrama:agent-session-created', { detail: { sessionId: result.agent_session_id } }))
      }
      setOpen(true)
      await load()
      onPlanChanged?.()
    } catch (storyboardError) {
      setError(errorText(storyboardError, '生成分镜失败'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="mt-3 min-w-0 max-w-full overflow-hidden rounded-lg border border-border-soft bg-canvas">
      <div className="flex flex-wrap items-center gap-2 border-b border-border-soft px-2.5 py-1.5">
        <button onClick={() => setOpen((value) => !value)} className="flex items-center gap-1.5 text-[11px] font-medium text-ink hover:text-accent">
          <span className="text-[9px] text-ink-faint">{open ? '▼' : '▶'}</span>场景视频生产
        </button>
        {plan && plan.segments.length > 0 && (
          <span className="font-mono text-[10px] text-ink-faint">
            {plan.segments.length} 个生成段 · {plan.segments.reduce((sum, item) => sum + item.shots.length, 0)} 镜头 · 输出 {plan.segments.length} 条视频
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {open && <>
            <button onClick={() => void autoStoryboard()} disabled={loading} className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50">
              {loading ? '生成分镜中…' : plan?.segments.length ? '重新生成分镜' : '生成分镜'}
            </button>
            <button onClick={() => void load()} disabled={loading} className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50">刷新段方案</button>
          </>}
        </div>
      </div>

      {error && (
        <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/65 p-4 backdrop-blur-[2px]" onClick={() => setError(null)}>
          <div role="dialog" aria-modal="true" className="w-full max-w-md rounded-xl border border-bad/45 bg-surface p-4 shadow-2xl" onClick={(event) => event.stopPropagation()}>
            <h3 className="text-sm font-semibold text-ink">操作未完成</h3>
            <p className="mt-2 whitespace-pre-line text-[12px] leading-relaxed text-ink-dim">{error}</p>
            <div className="mt-4 flex justify-end"><button className="btn-primary px-4 py-1.5 text-[12px]" onClick={() => setError(null)}>知道了</button></div>
          </div>
        </div>
      )}

      {!open ? null : !plan ? (
        <div className="p-2.5 text-[11px] text-ink-faint">{loading ? '成片方案加载中…' : ''}</div>
      ) : plan.segments.length === 0 ? (
        <div className="flex flex-wrap items-center gap-2 p-2.5">
          <span className="text-[11px] text-ink-dim">这一场还没拆镜。生成分镜后，每个视频生成段会在这里上下排列。</span>
          <button onClick={() => void autoStoryboard()} disabled={loading} className="btn-primary ml-auto py-1 text-[11px] disabled:opacity-50">{loading ? '生成分镜中…' : '生成分镜'}</button>
        </div>
      ) : (
        <div className="min-w-0 max-w-full space-y-4 overflow-hidden p-2.5">
          <div className="rounded-lg border border-accent/20 bg-accent/[0.055] px-3 py-2.5">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
              <span className="font-medium text-accent">本场直接生产</span>
              <span className="text-ink-dim">{plan.segments.length} 个生成段按顺序上下排列</span>
              <span className="text-ink-faint">·</span>
              <span className="text-ink-dim">每段独立生成一条视频</span>
            </div>
          </div>
          {plan.segments.map((segment) => (
            <SceneSegmentWorkbench
              key={segment.id}
              projectId={projectId}
              scene={scene}
              plan={plan}
              seg={segment}
              gen={gen}
              voiceAssets={voiceAssets}
              onVoiceAssetsChanged={reloadVoiceAssets}
            />
          ))}
          {plan.segments.length > 1 && (
            <SeamPanel
              sceneId={sceneId}
              onChanged={() => {
                void load()
                onPlanChanged?.()
              }}
            />
          )}
          {gen.error && <p className="rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">{gen.error}</p>}
        </div>
      )}
    </div>
  )
}
