import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'

import { api, ApiError } from '@/api/client'
import type { SceneVideoPlan } from '@/api/types'

type Segment = SceneVideoPlan['segments'][number]
type StageLayout = NonNullable<Segment['stage_layout']>

function cloneLayout(value: StageLayout): StageLayout {
  return JSON.parse(JSON.stringify(value)) as StageLayout
}

function positionLabel(x: number, y: number): string {
  const horizontal = x < 42 ? '西' : x > 58 ? '东' : ''
  const vertical = y < 42 ? '北' : y > 58 ? '南' : ''
  return horizontal || vertical ? `${horizontal}${vertical}侧` : '中央表演区'
}

function rotationToCenter(x: number, y: number): number {
  return Math.round((Math.atan2(50 - y, 50 - x) * 180) / Math.PI)
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return `${error.message}${error.hint ? `\n${error.hint}` : ''}`
  return error instanceof Error ? error.message : '导演台操作失败'
}

export default function CameraDirectorConsole({
  open,
  segment,
  sceneImageUrl,
  onClose,
  onSaved,
}: {
  open: boolean
  segment: Segment
  sceneImageUrl?: string | null
  onClose: () => void
  onSaved?: () => Promise<void> | void
}) {
  const [layout, setLayout] = useState<StageLayout | null>(segment.stage_layout)
  const [shotNo, setShotNo] = useState(segment.shots[0]?.shot_no ?? 1)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [dirty, setDirty] = useState(false)
  const [backgroundMode, setBackgroundMode] = useState<'map' | 'scene'>(sceneImageUrl ? 'scene' : 'map')
  const stageRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{ kind: 'character' | 'camera'; id: string } | null>(null)

  const automaticLayout = async () => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const result = await api.post<{ stage_layout: StageLayout; message: string }>(`/segments/${segment.id}/stage-layout/auto`)
      setLayout(result.stage_layout)
      setShotNo(result.stage_layout.shots[0]?.shot_no ?? shotNo)
      setDirty(false)
      setMessage(result.message)
      await onSaved?.()
    } catch (requestError) {
      setError(errorText(requestError))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!open) return
    setLayout(segment.stage_layout)
    setShotNo(segment.shots[0]?.shot_no ?? 1)
    setMessage('')
    setError('')
    setDirty(false)
    setBackgroundMode(sceneImageUrl ? 'scene' : 'map')
    if (!segment.stage_layout || segment.stage_layout.version < 2) void automaticLayout()
    // Opening a segment is the only automatic trigger. Saving/reloading must not regenerate it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, segment.id])

  const shotLayout = useMemo(
    () => layout?.shots.find((item) => item.shot_no === shotNo) ?? layout?.shots[0] ?? null,
    [layout, shotNo],
  )
  const shot = segment.shots.find((item) => item.shot_no === shotNo) ?? segment.shots[0]
  const anchorCharacter = shotLayout?.characters.find((item) => item.label === shot?.anchor_character)
    ?? shotLayout?.characters[0]
    ?? null
  const isConfirmed = layout?.source === 'manual' && layout.confirmed === true && !dirty

  const updatePoint = (x: number, y: number) => {
    const drag = dragRef.current
    if (!drag) return
    setDirty(true)
    setLayout((previous) => {
      if (!previous) return previous
      const next = cloneLayout(previous)
      next.source = 'manual'
      const label = positionLabel(x, y)
      if (drag.kind === 'character') {
        const target = next.shots.find((item) => item.shot_no === shotNo)?.characters.find((item) => item.anchor === drag.id)
        if (target) {
          target.x = x
          target.y = y
          target.position_label = label
          target.facing = rotationToCenter(x, y)
        }
      } else if (drag.kind === 'camera') {
        const target = next.shots.find((item) => item.shot_no === shotNo)?.camera
        if (target) {
          target.x = x
          target.y = y
          target.position_label = label
          target.rotation = rotationToCenter(x, y)
        }
      }
      return next
    })
  }

  const pointerPosition = (event: ReactPointerEvent<HTMLDivElement>) => {
    const rect = stageRef.current?.getBoundingClientRect()
    if (!rect) return null
    return {
      x: Math.max(4, Math.min(96, ((event.clientX - rect.left) / rect.width) * 100)),
      y: Math.max(4, Math.min(96, ((event.clientY - rect.top) / rect.height) * 100)),
    }
  }

  const save = async () => {
    if (!layout) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const result = await api.put<{ stage_layout: StageLayout; message: string }>(`/segments/${segment.id}/stage-layout`, { stage_layout: layout })
      setLayout(result.stage_layout)
      setDirty(false)
      setMessage(result.message)
      await onSaved?.()
    } catch (requestError) {
      setError(errorText(requestError))
    } finally {
      setBusy(false)
    }
  }

  const updateCamera = (field: 'camera_side' | 'shot_size' | 'camera_view' | 'camera_move', value: string) => {
    setDirty(true)
    setLayout((previous) => {
      if (!previous) return previous
      const next = cloneLayout(previous)
      next.source = 'manual'
      const target = next.shots.find((item) => item.shot_no === shotNo)?.camera
      if (target) target[field] = value
      return next
    })
  }

  const inheritPrevious = () => {
    if ((layout?.shots.findIndex((item) => item.shot_no === shotNo) ?? -1) <= 0) return
    setDirty(true)
    setLayout((previous) => {
      if (!previous) return previous
      const next = cloneLayout(previous)
      const index = next.shots.findIndex((item) => item.shot_no === shotNo)
      if (index <= 0) return previous
      next.source = 'manual'
      next.shots[index].characters = JSON.parse(JSON.stringify(next.shots[index - 1].characters)) as StageLayout['shots'][number]['characters']
      next.shots[index].camera.camera_side = next.shots[index - 1].camera.camera_side
      next.shots[index].camera.background_anchor = next.shots[index - 1].camera.background_anchor
      return next
    })
    setMessage('已继承上一镜人物站位、拍摄侧和背景参照')
  }

  const reverseCamera = () => {
    setDirty(true)
    setLayout((previous) => {
      if (!previous) return previous
      const next = cloneLayout(previous)
      const camera = next.shots.find((item) => item.shot_no === shotNo)?.camera
      if (!camera) return previous
      next.source = 'manual'
      camera.x = 100 - camera.x
      camera.y = 100 - camera.y
      camera.position_label = positionLabel(camera.x, camera.y)
      camera.rotation = rotationToCenter(camera.x, camera.y)
      camera.camera_side = camera.camera_side.includes('A') ? '主轴B侧' : '主轴A侧'
      return next
    })
    setMessage('已创建反打机位，请确认是否允许换侧')
  }

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[140] flex items-center justify-center bg-black/75 p-3 backdrop-blur-sm" onClick={onClose}>
      <div role="dialog" aria-modal="true" className="flex h-[min(92vh,920px)] w-full max-w-[1540px] flex-col overflow-hidden rounded-xl border border-accent/35 bg-canvas shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <header className="flex flex-wrap items-center gap-3 border-b border-border-soft bg-surface/80 px-4 py-3">
          <h2 className="text-[16px] font-semibold text-ink">导演台 · 镜头连续性</h2>
          <span className={`rounded-full px-2 py-1 text-[10px] ${isConfirmed ? 'bg-ok/10 text-ok' : dirty ? 'bg-accent/10 text-accent' : 'bg-warn/10 text-warn'}`}>
            {isConfirmed ? '● 已确认并同步' : dirty ? '● 有未同步修改' : '● 自动建议 · 待确认'}
          </span>
          <span className="text-[11px] text-ink-faint">生成段 {segment.segment_no} · {segment.target_duration_s}s · {segment.shots.length} 镜</span>
          <div className="ml-auto flex items-center gap-2">
            <button type="button" disabled={busy} onClick={() => void automaticLayout()} className="rounded-md border border-border px-3 py-1.5 text-[11px] text-ink-dim hover:border-accent/45 hover:text-ink disabled:opacity-50">重新生成建议</button>
            <button type="button" disabled={busy || !layout} onClick={() => void save()} className="rounded-md bg-accent px-4 py-1.5 text-[11px] font-medium text-black hover:bg-accent/90 disabled:opacity-50">{busy ? '处理中…' : '确认并同步'}</button>
            <button type="button" aria-label="关闭" onClick={onClose} className="rounded p-1 text-lg text-ink-faint hover:bg-white/5 hover:text-ink">×</button>
          </div>
        </header>

        {error && <div className="border-b border-bad/30 bg-bad/10 px-4 py-2 text-[11px] text-bad whitespace-pre-line">{error}</div>}
        {message && <div className="border-b border-ok/25 bg-ok/5 px-4 py-2 text-[11px] text-ok">{message}</div>}

        {!layout || !shotLayout ? (
          <div className="flex flex-1 items-center justify-center text-[12px] text-ink-faint">{busy ? '正在根据剧本调度自动布置场景…' : '暂时没有可用的场景布置'}</div>
        ) : (
          <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_330px]">
            <main className="flex min-h-0 flex-col border-r border-border-soft">
              <div className="flex items-center gap-2 border-b border-border-soft px-3 py-2 text-[10px]">
                <span className="font-medium text-ink">{layout.scene_label}</span>
                <span className="rounded bg-white/5 px-1.5 py-0.5 text-ink-faint">空间建议</span>
                <span className="ml-auto text-ink-faint">拖动人物和当前摄影机进行确认</span>
                <div className="flex rounded border border-border-soft bg-canvas/75 p-0.5">
                  <button type="button" disabled={!sceneImageUrl} onClick={() => setBackgroundMode('scene')} className={`rounded px-2 py-1 text-[9px] disabled:opacity-35 ${backgroundMode === 'scene' ? 'bg-accent/15 text-accent' : 'text-ink-faint hover:text-ink-dim'}`}>俯视图</button>
                  <button type="button" onClick={() => setBackgroundMode('map')} className={`rounded px-2 py-1 text-[9px] ${backgroundMode === 'map' ? 'bg-white/10 text-ink' : 'text-ink-faint hover:text-ink-dim'}`}>示意图</button>
                </div>
              </div>
              <div
                ref={stageRef}
                className="relative m-3 min-h-[430px] flex-1 touch-none overflow-hidden rounded-lg border border-accent/20 bg-[#18201f]"
                onPointerMove={(event) => {
                  if (!dragRef.current) return
                  const point = pointerPosition(event)
                  if (point) updatePoint(point.x, point.y)
                }}
                onPointerUp={() => { dragRef.current = null }}
                onPointerCancel={() => { dragRef.current = null }}
              >
                <div className="absolute inset-5 overflow-hidden rounded border-2 border-white/10 bg-[#1b2523]">
                  {backgroundMode === 'scene' && sceneImageUrl && (
                    <>
                      <img
                        src={sceneImageUrl}
                        alt={`${layout.scene_label}场景设定图的俯视区域`}
                        className="pointer-events-none absolute h-[200%] w-[200%] max-w-none object-fill opacity-50 saturate-75"
                        style={{ left: '-100%', top: '-100%' }}
                      />
                      <div className="pointer-events-none absolute inset-0 bg-[#10201d]/45" />
                    </>
                  )}
                  <div className="pointer-events-none absolute inset-0 bg-[linear-gradient(rgba(255,255,255,.035)_1px,transparent_1px),linear-gradient(90deg,rgba(255,255,255,.035)_1px,transparent_1px)] bg-[size:32px_32px]" />
                  <span className="absolute bottom-2 right-2 rounded bg-black/65 px-2 py-1 text-[8px] text-ink-faint">
                    {backgroundMode === 'scene' && sceneImageUrl ? '从四视图提取的俯视区域 · 需人工确认' : '无可靠俯视图 · 仅作相对位置示意'}
                  </span>
                </div>
                {backgroundMode === 'map' && <div className="absolute left-1/2 top-1/2 h-32 w-44 -translate-x-1/2 -translate-y-1/2 rounded-lg border border-accent/25 bg-[#263432]/80 shadow-xl">
                  <div className="absolute inset-3 rounded border border-white/10 bg-[#244c3a]" />
                  <span className="absolute inset-0 flex items-center justify-center text-center text-[10px] font-medium text-ink-dim">{layout.zone_label}</span>
                </div>}
                <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox="0 0 100 100" preserveAspectRatio="none">
                  {anchorCharacter && (
                    <line x1={shotLayout.camera.x} y1={shotLayout.camera.y} x2={anchorCharacter.x} y2={anchorCharacter.y} stroke="rgba(39,208,231,.42)" strokeWidth="0.35" strokeDasharray="1.5 1" />
                  )}
                </svg>
                {shotLayout.characters.map((item, index) => (
                  <button key={item.anchor} type="button" onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); dragRef.current = { kind: 'character', id: item.anchor } }} className="group absolute -translate-x-1/2 -translate-y-1/2" style={{ left: `${item.x}%`, top: `${item.y}%` }}>
                    <span className={`flex h-9 w-9 items-center justify-center rounded-full border-2 shadow-lg ${['border-[#ef7d95] bg-[#5c2834]', 'border-accent bg-[#174a54]', 'border-ok bg-[#1f493b]', 'border-[#b88cff] bg-[#402d58]'][index % 4]}`}>
                      <span className="text-[11px] font-semibold text-white">{item.label.slice(0, 1)}</span>
                    </span>
                    <span className="mt-1 block whitespace-nowrap rounded bg-black/75 px-1.5 py-0.5 text-[9px] text-ink">{item.label}</span>
                    <span className="absolute left-1/2 top-1/2 h-0.5 w-6 origin-left bg-white/55" style={{ transform: `rotate(${item.facing}deg)` }} />
                  </button>
                ))}
                <button type="button" onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); dragRef.current = { kind: 'camera', id: shotLayout.camera.anchor } }} className="absolute -translate-x-1/2 -translate-y-1/2 rounded-md border border-accent/70 bg-accent/15 px-2.5 py-1.5 text-[10px] font-medium text-accent shadow-[0_0_18px_rgba(39,208,231,.16)]" style={{ left: `${shotLayout.camera.x}%`, top: `${shotLayout.camera.y}%` }}>▣ {shotLayout.camera.label}</button>
              </div>
            </main>

            <aside className="min-h-0 overflow-y-auto bg-surface/45 p-3">
              <h3 className="text-[13px] font-semibold text-ink">当前镜头 · 镜 {shotNo}</h3>
              <p className="mt-1 text-[9px] leading-relaxed text-ink-faint">{shot?.narrative_function || shot?.action}</p>
              <div className="mt-3 space-y-2 text-[10px]">
                <label className="grid grid-cols-[64px_1fr] items-center gap-2"><span className="text-ink-faint">景别</span><select value={shotLayout.camera.shot_size} onChange={(event) => updateCamera('shot_size', event.target.value)} className="input py-1.5 text-[10px]"><option>{shotLayout.camera.shot_size}</option></select></label>
                <label className="grid grid-cols-[64px_1fr] items-center gap-2"><span className="text-ink-faint">机位</span><select value={shotLayout.camera.camera_view} onChange={(event) => updateCamera('camera_view', event.target.value)} className="input py-1.5 text-[10px]"><option>{shotLayout.camera.camera_view}</option></select></label>
                <label className="grid grid-cols-[64px_1fr] items-center gap-2"><span className="text-ink-faint">运镜</span><select value={shotLayout.camera.camera_move} onChange={(event) => updateCamera('camera_move', event.target.value)} className="input py-1.5 text-[10px]"><option>{shotLayout.camera.camera_move}</option></select></label>
                <label className="grid grid-cols-[64px_1fr] items-center gap-2"><span className="text-ink-faint">拍摄侧</span><select value={shotLayout.camera.camera_side} onChange={(event) => updateCamera('camera_side', event.target.value)} className="input py-1.5 text-[10px]"><option value={shotLayout.camera.camera_side}>{shotLayout.camera.camera_side}</option><option value="主轴A侧">主轴A侧</option><option value="主轴B侧">主轴B侧</option></select></label>
              </div>
              <div className={`mt-3 rounded-md border px-3 py-2 text-[10px] ${isConfirmed ? 'border-ok/30 bg-ok/5 text-ok' : 'border-warn/30 bg-warn/5 text-warn'}`}>
                {isConfirmed ? '✓ 布置已确认，可用于 H3' : '自动建议尚未确认，不会写入 H3'}
              </div>
              <div className="mt-2 rounded-md border border-border-soft bg-canvas/50 px-3 py-2 text-[9px] leading-relaxed text-ink-faint">
                <p><span className="text-ink-dim">摄影机：</span>{shotLayout.camera.position_label}</p>
                <p className="mt-1"><span className="text-ink-dim">背景参照：</span>{shotLayout.camera.background_anchor}</p>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2">
                <button type="button" disabled={layout.shots.findIndex((item) => item.shot_no === shotNo) <= 0} onClick={inheritPrevious} className="rounded border border-accent/45 bg-accent/10 px-2 py-2 text-[10px] text-accent disabled:opacity-35">继承上一镜</button>
                <button type="button" onClick={reverseCamera} className="rounded border border-border px-2 py-2 text-[10px] text-ink-dim hover:border-accent/45 hover:text-ink">反打</button>
              </div>
              <details className="mt-3 rounded border border-border-soft px-2 py-1.5 text-[9px] text-ink-faint">
                <summary className="cursor-pointer text-ink-dim">技术细节</summary>
                <p className="mt-1">自动结果只用于预览。点击“确认并同步”后，人物与摄影机位置才会转换为相对站位写入 H3。</p>
                <p className="mt-1">界面不再自动绘制未经确认的道具坐标、180° 轴线或视锥。</p>
              </details>
            </aside>
          </div>
        )}

        {layout && (
          <footer className="border-t border-border-soft bg-surface/65 px-3 py-2">
            <div className="mb-1.5 text-[10px] font-medium text-ink">镜头顺序</div>
            <div className="flex gap-2 overflow-x-auto pb-1">
              {segment.shots.map((item) => (
                <button key={item.shot_no} type="button" onClick={() => setShotNo(item.shot_no)} className={`min-w-[180px] rounded-md border px-3 py-2 text-left transition-colors ${shotNo === item.shot_no ? 'border-accent bg-accent/10' : 'border-border-soft bg-canvas/60 hover:border-border'}`}>
                  <div className="flex items-center gap-2 text-[10px]"><span className={shotNo === item.shot_no ? 'text-accent' : 'text-ink'}>镜 {item.shot_no}</span><span className="font-mono text-ink-faint">{item.duration_s}s</span></div>
                  <p className="mt-1 truncate text-[9px] text-ink-faint">{item.narrative_function || item.action}</p>
                </button>
              ))}
            </div>
          </footer>
        )}
      </div>
    </div>
  )
}
