import { useCallback, useEffect, useMemo, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { Beat, BeatKind, Episode, LockState, Scene } from '@/api/types'
import ScriptImportPanel from './ScriptImportPanel'

const KIND_LABEL: Record<BeatKind, string> = {
  action: '动作',
  dialogue: '台词',
  emotion: '情绪',
}

const KIND_TONE: Record<BeatKind, string> = {
  action: 'border-border bg-surface-2 text-ink-dim',
  dialogue: 'border-accent/40 bg-accent/10 text-accent',
  emotion: 'border-warn/40 bg-warn/10 text-warn',
}

function estFromDialogue(text: string): number {
  // 技能 F 铁律：台词按 3.5~6 字/秒倒推
  return text ? Math.max(1, Math.round(text.length / 4.5)) : 2
}

export default function ScriptPanel({
  projectId,
  locks,
  initialImportOpen = false,
}: {
  projectId: string
  locks: LockState
  initialImportOpen?: boolean
}) {
  const [episodes, setEpisodes] = useState<Episode[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [draft, setDraft] = useState<Episode | null>(null)
  const [sceneIdx, setSceneIdx] = useState(0)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dirty, setDirty] = useState(false)
  const [importOpen, setImportOpen] = useState(initialImportOpen)
  /** 导入完成后要跳到哪一集（等列表刷新后按集号定位） */
  const [pendingFocusNo, setPendingFocusNo] = useState<number | null>(null)

  const loadList = useCallback(async () => {
    setLoading(true)
    try {
      const data = await api.get<{ items: Episode[] }>(
        `/projects/${projectId}/episodes`,
      )
      setEpisodes(data.items)
      if (!activeId && data.items.length) setActiveId(data.items[0].id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [projectId, activeId])

  const loadDetail = useCallback(async (id: string) => {
    try {
      const data = await api.get<Episode>(`/episodes/${id}`)
      setDraft(data)
      setSceneIdx(0)
      setDirty(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    }
  }, [])

  useEffect(() => {
    void loadList()
  }, [loadList])

  useEffect(() => {
    if (activeId) void loadDetail(activeId)
  }, [activeId, loadDetail])

  // 导入/批量建集后，列表刷新完再跳到最后新建的那一集
  useEffect(() => {
    if (pendingFocusNo == null || !episodes.length) return
    const target = episodes.find((e) => e.episode_no === pendingFocusNo)
    if (target) {
      setActiveId(target.id)
      setPendingFocusNo(null)
    }
  }, [pendingFocusNo, episodes])

  const scene: Scene | undefined = draft?.scenes?.[sceneIdx]

  const totals = useMemo(() => {
    const beats = draft?.scenes?.flatMap((s) => s.beats) ?? []
    return {
      scenes: draft?.scenes?.length ?? 0,
      beats: beats.length,
      seconds: beats.reduce((n, b) => n + (b.est_seconds || 0), 0),
    }
  }, [draft])

  const patchDraft = (fn: (d: Episode) => void) => {
    setDraft((prev) => {
      if (!prev) return prev
      const next = structuredClone(prev)
      fn(next)
      return next
    })
    setDirty(true)
  }

  const updateScene = (patch: Partial<Scene>) =>
    patchDraft((d) => {
      const s = d.scenes?.[sceneIdx]
      if (s) Object.assign(s, patch)
    })

  const updateBeat = (bi: number, patch: Partial<Beat>) =>
    patchDraft((d) => {
      const b = d.scenes?.[sceneIdx]?.beats?.[bi]
      if (b) Object.assign(b, patch)
    })

  const addScene = () => {
    const newIdx = draft?.scenes?.length ?? 0
    patchDraft((d) => {
      const no = Math.max(0, ...(d.scenes ?? []).map((s) => s.scene_no)) + 1
      d.scenes = [
        ...(d.scenes ?? []),
        {
          id: `new-${no}`,
          scene_no: no,
          location: '',
          time_of_day: '',
          int_ext: '内景',
          source_start_s: 0,
          source_end_s: 0,
          asset_location: '',
          asset_zone: '',
          asset_description: '',
          dramatic_goal: '',
          power_geometry: '',
          characters: [],
          status: 'draft',
          beats: [],
        },
      ]
    })
    setSceneIdx(newIdx)
  }

  const addBeat = () =>
    patchDraft((d) => {
      const s = d.scenes?.[sceneIdx]
      if (!s) return
      const no = Math.max(0, ...s.beats.map((b) => b.beat_no)) + 1
      s.beats = [
        ...s.beats,
        {
          id: `new-${no}`,
          beat_no: no,
          kind: 'action',
          characters: [],
          dialogue: '',
          action: '',
          stage_note: '',
          tone: '',
          est_seconds: 2,
        },
      ]
    })

  const removeBeat = (bi: number) =>
    patchDraft((d) => {
      const s = d.scenes?.[sceneIdx]
      if (!s) return
      s.beats = s.beats.filter((_, i) => i !== bi).map((b, i) => ({ ...b, beat_no: i + 1 }))
    })

  const save = async () => {
    if (!draft) return
    setSaving(true)
    setError(null)
    try {
      const payload = {
        project_id: projectId,
        episode_no: draft.episode_no,
        title: draft.title,
        logline: draft.logline,
        target_duration_s: draft.target_duration_s,
        scenes: (draft.scenes ?? []).map((s) => ({
          scene_no: s.scene_no,
          location: s.location,
          time_of_day: s.time_of_day,
          int_ext: s.int_ext,
          source_start_s: s.source_start_s,
          source_end_s: s.source_end_s,
          asset_location: s.asset_location,
          asset_zone: s.asset_zone,
          asset_description: s.asset_description,
          dramatic_goal: s.dramatic_goal,
          power_geometry: s.power_geometry,
          characters: s.characters,
          beats: s.beats.map((b) => ({
            beat_no: b.beat_no,
            kind: b.kind,
            characters: b.characters,
            dialogue: b.dialogue,
            action: b.action,
            tone: b.tone,
            stage_note: b.stage_note,
            est_seconds: b.est_seconds,
          })),
        })),
      }
      const saved = await api.put<Episode>(`/episodes/${draft.id}`, payload)
      setDraft(saved)
      setDirty(false)
      await loadList()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const createEpisode = async () => {
    const no = Math.max(0, ...episodes.map((e) => e.episode_no)) + 1
    try {
      const ep = await api.post<Episode>(`/projects/${projectId}/episodes`, {
        episode_no: no,
        title: `第${no}集`,
        target_duration_s: locks.target_duration_s,
      })
      await loadList()
      setActiveId(ep.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '建集失败')
    }
  }

  if (loading) {
    return <div className="card p-8 text-center text-sm text-ink-dim">加载中…</div>
  }

  return (
    <div className="space-y-3">
      {error && (
        <div className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
          {error}
        </div>
      )}

      <div className="flex items-center gap-2">
        <span className="text-[11px] text-ink-faint">
          写好剧本后切「分镜 · 机位」；或先贴一段现成文本让规则解析起头
        </span>
        <button
          onClick={() => setImportOpen((v) => !v)}
          className="btn-secondary ml-auto h-7 px-2.5 text-[11.5px]"
        >
          {importOpen ? '收起导入' : '导入剧本'}
        </button>
      </div>

      {importOpen && (
        <ScriptImportPanel
          projectId={projectId}
          locks={locks}
          nextEpisodeNo={Math.max(0, ...episodes.map((e) => e.episode_no)) + 1}
          onImported={(nos) => {
            setImportOpen(false)
            setPendingFocusNo(nos.length ? nos[nos.length - 1] : null)
            void loadList()
          }}
          onClose={() => setImportOpen(false)}
        />
      )}

      <div className="grid gap-3 lg:grid-cols-[200px_240px_1fr]">
        {/* 左：集 */}
        <aside className="card flex max-h-[70vh] flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-border px-3 py-2">
            <span className="text-xs font-medium">分集</span>
            <button
              onClick={() => void createEpisode()}
              className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent"
            >
              + 新建
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5">
            {episodes.length === 0 && (
              <p className="px-2 py-6 text-center text-[11px] text-ink-faint">
                还没有分集
              </p>
            )}
            {episodes.map((e) => (
              <button
                key={e.id}
                onClick={() => setActiveId(e.id)}
                className={`mb-1 w-full rounded px-2 py-1.5 text-left text-xs transition-colors ${
                  activeId === e.id
                    ? 'bg-white/[0.09] font-medium text-ink'
                    : 'text-ink-dim hover:bg-white/[0.05] hover:text-ink'
                }`}
              >
                第 {e.episode_no} 集
                <span className="ml-1 text-[10px] text-ink-faint">{e.title}</span>
              </button>
            ))}
          </div>
        </aside>

        {/* 中：场 */}
        <aside className="card flex max-h-[70vh] flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-border px-3 py-2">
            <span className="text-xs font-medium">场次</span>
            <button
              onClick={addScene}
              disabled={!draft}
              className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-40"
            >
              + 新建
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5">
            {(draft?.scenes ?? []).length === 0 && (
              <p className="px-2 py-6 text-center text-[11px] text-ink-faint">还没有场次</p>
            )}
            {(draft?.scenes ?? []).map((s, i) => (
              <button
                key={s.id}
                onClick={() => setSceneIdx(i)}
                className={`mb-1 w-full rounded px-2 py-1.5 text-left text-xs transition-colors ${
                  sceneIdx === i
                    ? 'bg-white/[0.09] font-medium text-ink'
                    : 'text-ink-dim hover:bg-white/[0.05] hover:text-ink'
                }`}
              >
                场 {s.scene_no}
                <span className="ml-1 truncate text-[10px] text-ink-faint">
                  {s.location || '未填地点'}
                </span>
                <span className="ml-1 font-mono text-[10px] text-ink-faint">
                  {s.beats.length}拍
                </span>
              </button>
            ))}
          </div>
          <div className="border-t border-border px-3 py-2 font-mono text-[10px] text-ink-faint">
            {totals.scenes}场 {totals.beats}拍 {totals.seconds}s
          </div>
        </aside>

        {/* 右：场详情 + 节拍 */}
        <section className="card min-h-[300px] p-4">
          {!draft && <p className="text-sm text-ink-dim">先建一集</p>}
          {draft && !scene && (
            <p className="text-sm text-ink-dim">左边点「+ 新建」加一场</p>
          )}

          {draft && scene && (
            <>
              <div className="mb-3 grid gap-2 sm:grid-cols-3">
                <label className="block">
                  <span className="mb-1 block text-[10px] text-ink-faint">地点</span>
                  <input
                    className="field-sm"
                    value={scene.location}
                    onChange={(e) => updateScene({ location: e.target.value })}
                    placeholder="堂屋"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] text-ink-faint">时间</span>
                  <input
                    className="field-sm"
                    value={scene.time_of_day}
                    onChange={(e) => updateScene({ time_of_day: e.target.value })}
                    placeholder="夜"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] text-ink-faint">内外景</span>
                  <select
                    className="field-sm"
                    value={scene.int_ext}
                    onChange={(e) => updateScene({ int_ext: e.target.value })}
                  >
                    <option value="内景">内景</option>
                    <option value="外景">外景</option>
                  </select>
                </label>
              </div>

              <label className="mb-2 block">
                <span className="mb-1 block text-[10px] text-ink-faint">戏剧任务</span>
                <input
                  className="field-sm"
                  value={scene.dramatic_goal}
                  onChange={(e) => updateScene({ dramatic_goal: e.target.value })}
                  placeholder="这场戏要达成什么"
                />
              </label>

              <div className="mb-3 flex items-center justify-between">
                <span className="text-xs font-medium">节拍</span>
                <button
                  onClick={addBeat}
                  className="rounded border border-border px-2 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent"
                >
                  + 加节拍
                </button>
              </div>

              <div className="space-y-1.5">
                {scene.beats.length === 0 && (
                  <p className="py-6 text-center text-[11px] text-ink-faint">
                    节拍是分镜的锚点，先写几个
                  </p>
                )}
                {scene.beats.map((b, bi) => (
                  <div
                    key={b.id}
                    className="rounded-lg border border-border-soft bg-canvas p-2"
                  >
                    <div className="flex items-center gap-1.5">
                      <span className="w-6 shrink-0 text-center font-mono text-[10px] text-ink-faint">
                        {b.beat_no}
                      </span>
                      <select
                        value={b.kind}
                        onChange={(e) =>
                          updateBeat(bi, { kind: e.target.value as BeatKind })
                        }
                        className={`rounded border px-1.5 py-0.5 text-[10px] ${KIND_TONE[b.kind]}`}
                      >
                        {(['action', 'dialogue', 'emotion'] as BeatKind[]).map((k) => (
                          <option key={k} value={k}>
                            {KIND_LABEL[k]}
                          </option>
                        ))}
                      </select>
                      <input
                        className="field-sm flex-1"
                        value={b.kind === 'dialogue' ? b.dialogue : b.action}
                        onChange={(e) =>
                          updateBeat(
                            bi,
                            b.kind === 'dialogue'
                              ? {
                                  dialogue: e.target.value,
                                  est_seconds: estFromDialogue(e.target.value),
                                }
                              : { action: e.target.value },
                          )
                        }
                        placeholder={
                          b.kind === 'dialogue' ? '台词原样写，含标点' : '动作描述'
                        }
                      />
                      <input
                        className="field-sm !w-24 shrink-0 text-center"
                        value={b.tone}
                        onChange={(e) => updateBeat(bi, { tone: e.target.value })}
                        placeholder="语气"
                      />
                      <input
                        type="number"
                        min={1}
                        className="field-sm !w-12 shrink-0 text-center font-mono"
                        value={b.est_seconds}
                        onChange={(e) =>
                          updateBeat(bi, { est_seconds: Number(e.target.value) || 1 })
                        }
                      />
                      <button
                        onClick={() => removeBeat(bi)}
                        className="shrink-0 px-1 text-[10px] text-ink-faint hover:text-bad"
                        title="删除该节拍"
                      >
                        ✕
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}

          <div className="mt-4 flex items-center gap-3 border-t border-border pt-3">
            <span className="text-[11px] text-ink-faint">
              {dirty ? '有未保存改动' : '已同步'}
            </span>
            <button
              className="btn-primary ml-auto"
              onClick={() => void save()}
              disabled={saving || !dirty}
            >
              {saving ? '保存中…' : '保存整集'}
            </button>
          </div>
        </section>
      </div>
    </div>
  )
}
