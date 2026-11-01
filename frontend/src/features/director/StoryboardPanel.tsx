import { useCallback, useEffect, useMemo, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type {
  CameraEnums,
  CompileResult,
  Episode,
  GenerationTask,
  QcIssue,
  Scene,
  Segment,
  Shot,
} from '@/api/types'
import { ImageLightbox, ShotImageCell } from '@/features/generation/ImageParts'
import {
  generationStatusLabel,
  isActive,
  shotPrompt,
  useGeneration,
} from '@/features/generation/useGeneration'

// 与后端 camera_rules 保持一致的本地即时校验（保存后仍以后端为准）
const WIDE = new Set(['全景', '中景', '中近景'])

function localIssues(shots: Shot[], target: number): QcIssue[] {
  const out: QcIssue[] = []
  const sorted = [...shots].sort((a, b) => a.shot_no - b.shot_no)

  for (const s of sorted) {
    if (WIDE.has(s.shot_size) && s.camera_view === '侧面90°') {
      out.push({
        rule: 'M1',
        severity: 'fail',
        message: `镜头${s.shot_no}：${s.shot_size}配 90° 侧拍`,
        hint: '中景及全景必须 30°–60° 斜角，只有近景/特写允许 90°',
      })
    }
  }
  for (let i = 1; i < sorted.length; i++) {
    const a = sorted[i - 1]
    const b = sorted[i]
    if (a.shot_size === b.shot_size && a.camera_view === b.camera_view) {
      out.push({
        rule: 'M2',
        severity: 'warn',
        message: `镜头${a.shot_no}→${b.shot_no}：同景别同机位`,
        hint: '景别阶梯跃迁，换景别或换视角',
      })
    }
  }
  const total = sorted.reduce((n, s) => n + s.duration_s, 0)
  if (target > 0 && Math.abs(total - target) > 0.05) {
    out.push({
      rule: 'M5',
      severity: 'fail',
      message: `镜时长和 ${total.toFixed(1)}s ≠ 段目标 ${target}s`,
      hint: '时长必须守恒',
    })
  }
  return out
}

const SEV_TONE = {
  fail: 'border-bad/40 bg-bad/10 text-bad',
  warn: 'border-warn/40 bg-warn/10 text-warn',
  info: 'border-accent/40 bg-accent/10 text-accent',
} as const

const QC_TONE = {
  ok: 'border-ok/40 bg-ok/10 text-ok',
  warn: 'border-warn/40 bg-warn/10 text-warn',
  fail: 'border-bad/40 bg-bad/10 text-bad',
  stale: 'border-border bg-surface-2 text-ink-dim',
} as const

const SIZE_COLOR: Record<string, string> = {
  全景: '#1f6feb',
  中景: '#2f81f7',
  中近景: '#57abff',
  近景: '#a371f7',
  特写: '#db61a2',
  极微距特写ECU: '#f85149',
  极宏观大远景EWS: '#3fb950',
}

function newShot(no: number, beatNo: number): Shot {
  return {
    id: `new-${no}`,
    shot_no: no,
    beat_start: beatNo,
    beat_end: beatNo,
    duration_s: 2,
    shot_size: '中景',
    camera_view: '斜角30-60°',
    camera_move: '固定',
    anchor_character: '',
    action: '',
    sound: '',
    dialogue: '',
    tone: '',
    light: '',
    keyframe_asset_id: null,
  }
}

function SegmentCard({
  seg,
  scene,
  enums,
  projectId,
  gen,
  onSaved,
}: {
  seg: Segment
  scene: Scene
  enums: CameraEnums
  projectId: string
  gen: ReturnType<typeof useGeneration>
  onSaved: (s: Segment) => void
}) {
  const [shots, setShots] = useState<Shot[]>(seg.shots)
  const [target, setTarget] = useState(seg.target_duration_s)
  const [beatStart, setBeatStart] = useState(seg.beat_start)
  const [beatEnd, setBeatEnd] = useState(seg.beat_end)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [compiled, setCompiled] = useState<CompileResult | null>(null)
  const [preview, setPreview] = useState<GenerationTask | null>(null)
  const [soundDesign, setSoundDesign] = useState(seg.seven_seg_json?.sound_design ?? '')
  const [blockingText, setBlockingText] = useState(
    (seg.seven_seg_json?.blocking?.positions ?? []).join('\n'),
  )

  useEffect(() => {
    setShots(seg.shots)
    setTarget(seg.target_duration_s)
    setBeatStart(seg.beat_start)
    setBeatEnd(seg.beat_end)
    setSoundDesign(seg.seven_seg_json?.sound_design ?? '')
    setBlockingText((seg.seven_seg_json?.blocking?.positions ?? []).join('\n'))
  }, [seg])

  const issues = useMemo(() => localIssues(shots, target), [shots, target])
  const worst = issues.some((i) => i.severity === 'fail')
    ? 'fail'
    : issues.length
      ? 'warn'
      : 'ok'
  const totalSeconds = shots.reduce((n, s) => n + s.duration_s, 0)

  const patchShot = (idx: number, patch: Partial<Shot>) =>
    setShots((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)))

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const saved = await api.put<Segment>('/segments', {
        project_id: projectId,
        scene_id: scene.id,
        segment_no: seg.segment_no,
        beat_start: beatStart,
        beat_end: beatEnd,
        target_duration_s: target,
        seven_seg: {
          sound_design: soundDesign,
          blocking: {
            positions: blockingText
              .split('\n')
              .map((s) => s.trim())
              .filter(Boolean),
          },
        },
        shots: shots.map((s) => ({
          shot_no: s.shot_no,
          beat_start: s.beat_start,
          beat_end: s.beat_end,
          duration_s: s.duration_s,
          shot_size: s.shot_size,
          camera_view: s.camera_view,
          camera_move: s.camera_move,
          anchor_character: s.anchor_character,
          action: s.action,
          sound: s.sound,
          dialogue: s.dialogue,
          tone: s.tone,
          light: s.light,
        })),
      })
      onSaved(saved)
    } catch (err) {
      setError(err instanceof ApiError ? `${err.message}${err.hint ? ` · ${err.hint}` : ''}` : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const compile = async () => {
    setError(null)
    try {
      const data = await api.post<CompileResult>(`/segments/${seg.id}/compile`)
      setCompiled(data)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '编译失败')
    }
  }

  /** 用当前机位三要素 + 动作自动拼提示词出图；force 用于同参数重出 */
  const generateOne = (shot: Shot, force = false) =>
    gen.submit(
      {
        prompt: shotPrompt(shot, scene, seg),
        targetKind: 'shot',
        targetId: shot.id,
        aspectRatio: seg.ratio || '9:16',
        force,
      },
      `shot-${shot.id}`,
    )

  const generateMissing = async () => {
    for (const s of shots) {
      const t = gen.byTarget[s.id]
      if (t?.status === 'succeeded') continue
      if (t && ['queued', 'submitted', 'running'].includes(t.status)) continue
      await generateOne(s)
    }
  }

  const missingCount = shots.filter((s) => gen.byTarget[s.id]?.status !== 'succeeded').length

  return (
    <div className="card p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-medium text-ink">生成段 {seg.segment_no}</span>
        <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] text-accent">
          {shots.length} 镜头 · 输出 1 条视频
        </span>
        <span
          className={`rounded border px-1.5 py-0.5 text-[10px] ${QC_TONE[worst]}`}
        >
          {worst === 'ok' ? '通过' : worst === 'fail' ? `${issues.filter((i) => i.severity === 'fail').length} 项违规` : `${issues.length} 项提示`}
        </span>
        <label className="flex items-center gap-1 text-[10px] text-ink-faint">
          节拍
          <input
            type="number"
            className="field-sm !w-11 shrink-0 text-center font-mono"
            value={beatStart}
            onChange={(e) => setBeatStart(Number(e.target.value) || 1)}
          />
          –
          <input
            type="number"
            className="field-sm !w-11 shrink-0 text-center font-mono"
            value={beatEnd}
            onChange={(e) => setBeatEnd(Number(e.target.value) || 1)}
          />
        </label>
        <label className="flex items-center gap-1 text-[10px] text-ink-faint">
          目标
          <input
            type="number"
            className="field-sm !w-12 shrink-0 text-center font-mono"
            value={target}
            onChange={(e) => setTarget(Number(e.target.value) || 0)}
          />
          s
        </label>
        <span
          className={`font-mono text-[10px] ${
            Math.abs(totalSeconds - target) > 0.05 ? 'text-bad' : 'text-ok'
          }`}
        >
          镜和 {totalSeconds.toFixed(1)}s
        </span>

        <div className="ml-auto flex gap-1.5">
          <button
            onClick={() => setShots((p) => [...p, newShot(p.length + 1, beatStart)])}
            className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent"
          >
            + 加镜
          </button>
          <button
            onClick={() => void compile()}
            className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent"
          >
            检查段提示词
          </button>
          <button
            onClick={() => void save()}
            disabled={saving}
            className="rounded bg-accent-soft px-2 py-0.5 text-[10px] font-medium text-white hover:bg-accent disabled:opacity-50"
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>

      <p className="mb-2 rounded border border-accent/20 bg-accent/[0.04] px-2 py-1.5 text-[10px] leading-relaxed text-ink-faint">
        这里仅编辑段内镜头的机位、动作和时长。保存后，整段共用场景资产、整段故事板和一份 H3 提示词，只提交一次视频任务。
      </p>

      {/* 机位节奏条：一眼看出是否连续撞景别 */}
      <div className="mb-2 flex h-2 overflow-hidden rounded">
        {shots.map((s) => (
          <div
            key={s.id}
            title={`镜${s.shot_no} ${s.shot_size}`}
            style={{
              width: `${Math.max(4, (s.duration_s / Math.max(totalSeconds, 0.1)) * 100)}%`,
              backgroundColor: SIZE_COLOR[s.shot_size] ?? '#6e7681',
            }}
            className="h-full"
          />
        ))}
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-[11px]">
          <thead>
            <tr className="border-b border-border text-left text-[10px] text-ink-faint">
              <th className="w-8 py-1">#</th>
              <th className="w-24 py-1">景别</th>
              <th className="w-24 py-1">视角</th>
              <th className="w-24 py-1">运镜</th>
              <th className="w-10 py-1">秒</th>
              <th className="w-20 py-1">锚定</th>
              <th className="py-1">动作 / 台词</th>
            </tr>
          </thead>
          <tbody>
            {shots.map((s, i) => (
              <tr key={s.id} className="border-b border-border-soft/60">
                <td className="py-1 font-mono text-ink-faint">{s.shot_no}</td>
                <td className="py-1">
                  <select
                    className="field-sm"
                    value={s.shot_size}
                    onChange={(e) => patchShot(i, { shot_size: e.target.value })}
                  >
                    {enums.shot_size.map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </td>
                <td className="py-1">
                  <select
                    className="field-sm"
                    value={s.camera_view}
                    onChange={(e) => patchShot(i, { camera_view: e.target.value })}
                  >
                    {enums.camera_view.map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </td>
                <td className="py-1">
                  <select
                    className="field-sm"
                    value={s.camera_move}
                    onChange={(e) => patchShot(i, { camera_move: e.target.value })}
                  >
                    {enums.camera_move.map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </td>
                <td className="py-1">
                  <input
                    type="number"
                    step="0.5"
                    min={0.5}
                    className="field px-1 py-0.5 text-center font-mono text-[10px]"
                    value={s.duration_s}
                    onChange={(e) =>
                      patchShot(i, { duration_s: Number(e.target.value) || 0.5 })
                    }
                  />
                </td>
                <td className="py-1">
                  <input
                    className="field-sm"
                    value={s.anchor_character}
                    onChange={(e) => patchShot(i, { anchor_character: e.target.value })}
                    placeholder="主体"
                  />
                </td>
                <td className="py-1">
                  <input
                    className="field-sm"
                    value={s.dialogue || s.action}
                    onChange={(e) =>
                      patchShot(
                        i,
                        s.dialogue ? { dialogue: e.target.value } : { action: e.target.value },
                      )
                    }
                    placeholder="动作或台词"
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details className="mt-2 rounded border border-border-soft bg-canvas">
        <summary className="cursor-pointer px-2 py-1.5 text-[10px] text-ink-dim hover:text-ink">
          可选 · 逐镜参考图
          <span className="ml-1 text-ink-faint">— 仅用于单镜诊断，不参与默认 H3 视频生成</span>
        </summary>
        <div className="border-t border-border-soft p-2">
          <div className="mb-2 flex items-center gap-2 text-[10px] text-ink-faint">
            <span>需要单独检查某个构图时再出图；正常生产只需整段故事板。</span>
            <button
              onClick={() => void generateMissing()}
              disabled={missingCount === 0}
              title={
                gen.currentModel
                  ? `用 ${gen.currentModel.label} 生成可选逐镜参考图（${gen.currentModel.points} 点/张）`
                  : '生成可选逐镜参考图'
              }
              className="ml-auto rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-40"
            >
              {missingCount > 0 ? `补齐 ${missingCount} 张` : '参考图已齐'}
            </button>
          </div>
          <div className="grid gap-2 sm:grid-cols-4 lg:grid-cols-6">
            {shots.map((shot) => (
              <div key={shot.id} className="rounded border border-border-soft bg-surface/50 p-1.5">
                <p className="mb-1 text-[9px] text-ink-faint">镜 {shot.shot_no}</p>
                <ShotImageCell
                  task={gen.byTarget[shot.id]}
                  busy={gen.busy[`shot-${shot.id}`]}
                  disabled={shot.id.startsWith('new-')}
                  disabledHint="新建的镜头要先保存，拿到真实 ID 才能出图"
                  onGenerate={() => void generateOne(shot)}
                  onPreview={setPreview}
                />
              </div>
            ))}
          </div>
        </div>
      </details>

      {issues.length > 0 && (
        <ul className="mt-2 space-y-1">
          {issues.map((i, idx) => (
            <li
              key={`${i.rule}-${idx}`}
              className={`rounded border px-2 py-1 text-[10px] ${SEV_TONE[i.severity]}`}
            >
              <span className="font-mono">{i.rule}</span> {i.message}
              <span className="ml-1 text-ink-faint">— {i.hint}</span>
            </li>
          ))}
        </ul>
      )}

      <div className="mt-2 rounded border border-border-soft bg-canvas px-2 py-1.5 text-[10px] leading-relaxed text-ink-faint">
        保存镜头编排后，请回到剧本页的「场景视频生产」确认整段故事板并生成视频。那里会按生成段统一绑定资产、编译漫剧老李 H3 提示词并提交一次任务。
      </div>

      {/* 七段式的段4 / 段6：站位声明与音效 */}
      <details className="mt-2 rounded-lg border border-border-soft bg-canvas">
        <summary className="cursor-pointer px-2 py-1.5 text-[10px] text-ink-dim hover:text-ink">
          站位声明（段4）· 音效（段6）
          {!blockingText && !soundDesign && (
            <span className="ml-1 text-ink-faint">— 未填会跳过该栏</span>
          )}
        </summary>
        <div className="space-y-2 border-t border-border-soft p-2">
          <label className="block">
            <span className="mb-1 block text-[10px] text-ink-faint">
              人物初始位（每行一人：@角色：方位·朝向·姿态）
            </span>
            <textarea
              className="field-sm h-20 w-full resize-y"
              value={blockingText}
              onChange={(e) => setBlockingText(e.target.value)}
              placeholder={'@赵敏：北窗下·靠东墙 · 朝向{南·面朝室内} · 姿态{立·双手负后}\n@林渊：堂下·靠南门 · 朝向{北·仰视高台}'}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[10px] text-ink-faint">
              音效设计（环境音 / 物理音 / 非语言人声；BGM 走 non_diegetic）
            </span>
            <input
              className="field-sm w-full"
              value={soundDesign}
              onChange={(e) => setSoundDesign(e.target.value)}
              placeholder="雨砸瓦顶、油灯爆芯、骨尺拍桌的闷响"
            />
          </label>
        </div>
      </details>

      {error && (
        <div className="mt-2 rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">
          {error}
        </div>
      )}

      {compiled && (
        <div className="mt-3 rounded-lg border border-border bg-canvas p-3">
          <div className="mb-2 flex items-center gap-2 text-[10px]">
            <span className="font-medium text-ink">七段式</span>
            <span
              className={`font-mono ${
                compiled.chars > compiled.budget.hard
                  ? 'text-bad'
                  : compiled.chars > compiled.budget.soft
                    ? 'text-warn'
                    : 'text-ok'
              }`}
            >
              {compiled.chars} {compiled.unit} / {compiled.budget.soft}–{compiled.budget.hard}
            </span>
            <span className={`rounded border px-1 ${QC_TONE[compiled.qc_status]}`}>
              {compiled.qc_status}
            </span>
            <button
              onClick={() => setCompiled(null)}
              className="ml-auto text-ink-faint hover:text-ink"
            >
              收起
            </button>
          </div>

          <div className="mb-2 space-y-1">
            {compiled.sections.map((s) => (
              <div key={s.code} className="flex items-center gap-2 text-[10px]">
                <span className="w-8 shrink-0 text-ink-faint">{s.code}</span>
                <span className="w-20 shrink-0">{s.title}</span>
                <div className="h-1.5 flex-1 overflow-hidden rounded bg-surface-2">
                  <div
                    className={`h-full ${s.over ? 'bg-warn' : 'bg-ok'}`}
                    style={{
                      width: `${Math.min(100, s.quota ? (s.chars / s.quota) * 100 : 0)}%`,
                    }}
                  />
                </div>
                <span className="w-16 shrink-0 text-right font-mono text-ink-faint">
                  {s.chars}/{s.quota}
                </span>
              </div>
            ))}
          </div>

          <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded bg-surface p-2 font-mono text-[10px] leading-relaxed text-ink-dim">
            {compiled.text}
          </pre>
        </div>
      )}

      {preview && (
        <ImageLightbox
          task={preview}
          busy={
            !!gen.busy[`shot-${preview.target_id}`] ||
            isActive(gen.byTarget[preview.target_id ?? ''])
          }
          progress={
            isActive(gen.byTarget[preview.target_id ?? ''])
              ? gen.byTarget[preview.target_id ?? '']?.progress ?? 0
              : undefined
          }
          statusLabel={
            gen.busy[`shot-${preview.target_id}`] &&
            !isActive(gen.byTarget[preview.target_id ?? ''])
              ? '提交中'
              : generationStatusLabel(gen.byTarget[preview.target_id ?? ''])
          }
          onClose={() => setPreview(null)}
          onRegenerate={() => {
            const target = shots.find((s) => s.id === preview.target_id)
            if (target) void generateOne(target, true)
            setPreview(null)
          }}
        />
      )}
    </div>
  )
}

export default function StoryboardPanel({ projectId }: { projectId: string }) {
  const [episodes, setEpisodes] = useState<Episode[]>([])
  const [episode, setEpisode] = useState<Episode | null>(null)
  const [sceneIdx, setSceneIdx] = useState(0)
  const [segments, setSegments] = useState<Segment[]>([])
  const [enums, setEnums] = useState<CameraEnums | null>(null)
  const [coverage, setCoverage] = useState<{
    missing: number[]
    ready: boolean
    beat_total: number
  } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const gen = useGeneration(projectId)

  const scene: Scene | undefined = episode?.scenes?.[sceneIdx]

  useEffect(() => {
    void (async () => {
      try {
        const [eps, cam] = await Promise.all([
          api.get<{ items: Episode[] }>(`/projects/${projectId}/episodes`),
          api.get<CameraEnums>('/camera-enums'),
        ])
        setEpisodes(eps.items)
        setEnums(cam)
        if (eps.items.length) {
          setEpisode(await api.get<Episode>(`/episodes/${eps.items[0].id}`))
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : '加载失败')
      }
    })()
  }, [projectId])

  const loadSegments = useCallback(async (sceneId: string) => {
    try {
      const data = await api.get<{ items: Segment[] }>(`/scenes/${sceneId}/segments`)
      setSegments(data.items)
    } catch {
      setSegments([])
    }
  }, [])

  useEffect(() => {
    if (scene) void loadSegments(scene.id)
  }, [scene, loadSegments])

  const refreshCoverage = async () => {
    if (!episode) return
    try {
      const data = await api.get<{
        scenes: { missing: number[]; ready: boolean; beat_total: number }[]
      }>(`/episodes/${episode.id}/beat-coverage`)
      const mine = data.scenes[sceneIdx]
      if (mine) setCoverage(mine)
    } catch {
      /* 忽略 */
    }
  }

  const addSegment = async () => {
    if (!scene) return
    const nextNo = Math.max(0, ...segments.map((s) => s.segment_no)) + 1
    const beats = scene.beats.map((b) => b.beat_no)
    const start = beats[0] ?? 1
    try {
      const seg = await api.put<Segment>('/segments', {
        project_id: projectId,
        scene_id: scene.id,
        segment_no: nextNo,
        beat_start: start,
        beat_end: start,
        target_duration_s: 8,
        shots: [newShot(1, start)],
      })
      setSegments((p) => [...p, seg])
    } catch (err) {
      setError(err instanceof ApiError ? `${err.message}${err.hint ? ` · ${err.hint}` : ''}` : '建段失败')
    }
  }

  if (error) {
    return <div className="card border-bad/40 p-4 text-xs text-bad">{error}</div>
  }
  if (!enums) {
    return <div className="card p-8 text-center text-sm text-ink-dim">加载中…</div>
  }
  if (episodes.length === 0) {
    return (
      <div className="card p-8 text-center text-sm text-ink-dim">
        还没有分集，先去「剧本」建一集
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {gen.currentModel?.provider === 'mock' && gen.configured.xibapi === false && (
        <div className="rounded border border-warn/40 bg-warn/10 px-2.5 py-1.5 text-[10px] leading-relaxed text-warn">
          出图当前走 Mock 占位（未配 <span className="font-mono">xibapi</span> Key）
          —— 队列、计费、落盘都是真的，只是画面是占位。
          到「管理 → 供应商密钥」填 Key 即自动切真接口，不用重启。
        </div>
      )}

      {gen.error && (
        <div className="flex items-start gap-2 rounded border border-bad/40 bg-bad/10 px-2.5 py-1.5 text-[10px] text-bad">
          <span className="flex-1">{gen.error}</span>
          <button onClick={() => gen.setError(null)} className="shrink-0 hover:underline">
            知道了
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <select
          className="field-sm !w-32 shrink-0"
          value={episode?.id ?? ''}
          onChange={(e) => {
            const found = episodes.find((x) => x.id === e.target.value)
            if (found) void api.get<Episode>(`/episodes/${found.id}`).then(setEpisode)
            setSceneIdx(0)
          }}
        >
          {episodes.map((e) => (
            <option key={e.id} value={e.id}>
              第{e.episode_no}集
            </option>
          ))}
        </select>

        <div className="flex gap-1">
          {(episode?.scenes ?? []).map((s, i) => (
            <button
              key={s.id}
              onClick={() => setSceneIdx(i)}
              className={`rounded border px-2 py-1 text-[11px] ${
                sceneIdx === i
                  ? 'border-white/20 bg-white/[0.10] text-ink'
                  : 'border-border text-ink-dim hover:text-ink'
              }`}
            >
              场{s.scene_no}
              {s.location ? ` · ${s.location}` : ''}
            </button>
          ))}
        </div>

        <button
          onClick={() => void refreshCoverage()}
          className="rounded border border-border px-2 py-1 text-[11px] text-ink-dim hover:border-accent/50 hover:text-accent"
        >
          查节拍覆盖
        </button>

        {coverage && (
          <span
            className={`rounded border px-2 py-1 text-[10px] ${
              coverage.ready ? QC_TONE.ok : SEV_TONE.fail
            }`}
          >
            {coverage.beat_total} 拍 ·{' '}
            {coverage.missing.length === 0
              ? '全覆盖'
              : `缺 ${coverage.missing.join(',')}`}
          </span>
        )}

        <div className="ml-auto flex items-center gap-1.5">
          <select
            className="field-sm !w-44 shrink-0"
            value={gen.model}
            onChange={(e) => gen.setModel(e.target.value)}
            title="出图模型与单价"
          >
            {gen.models.map((m) => (
              <option key={m.model} value={m.model}>
                {m.label} · {m.points}点
              </option>
            ))}
          </select>
          <button onClick={() => void addSegment()} className="btn-primary py-1 text-xs">
            + 新建段
          </button>
        </div>
      </div>

      {!scene && <div className="card p-8 text-center text-sm text-ink-dim">选一个场</div>}

      {scene && segments.length === 0 && (
        <div className="card p-8 text-center text-sm text-ink-dim">
          这场还没有段。点右上「+ 新建段」开始切分镜。
        </div>
      )}

      {scene &&
        segments.map((seg) => (
          <SegmentCard
            key={seg.id}
            seg={seg}
            scene={scene}
            enums={enums}
            projectId={projectId}
            gen={gen}
            onSaved={(s) => setSegments((p) => p.map((x) => (x.id === s.id ? s : x)))}
          />
        ))}
    </div>
  )
}
