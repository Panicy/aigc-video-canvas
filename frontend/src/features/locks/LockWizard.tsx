import { useMemo, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { LockDefinition, LockState } from '@/api/types'

const SEGMENT_MAX: Record<string, number> = {
  'seedance-2.5': 30,
  'seedance-2.0': 15,
  'minimax-h3': 15,
}

export function isMultiSegment(targetDurationS: number, modelVersion: string): boolean {
  const cap = SEGMENT_MAX[modelVersion]
  if (!cap || targetDurationS <= 0) return false
  return targetDurationS / cap > 1
}

function LockCard({
  def,
  value,
  highlighted,
  onPick,
}: {
  def: LockDefinition
  value: string | undefined
  highlighted: boolean
  onPick: (key: string, value: string) => void
}) {
  return (
    <section
      className={`card p-4 transition-colors ${
        highlighted ? 'border-accent/60' : ''
      }`}
    >
      <div className="mb-3 flex items-start gap-3">
        <span
          className={`mt-0.5 shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px] ${
            value
              ? 'border-ok/40 bg-ok/10 text-ok'
              : 'border-warn/40 bg-warn/10 text-warn'
          }`}
        >
          {def.code}
        </span>
        <div className="min-w-0">
          <h3 className="text-sm font-medium leading-tight">{def.title}</h3>
          <p className="mt-1 text-[11px] leading-relaxed text-ink-dim">{def.desc}</p>
        </div>
        {value && <span className="ml-auto shrink-0 text-xs text-ok">✓</span>}
      </div>

      <div className="grid gap-1.5 sm:grid-cols-2">
        {def.options.map((opt) => {
          const active = value === opt.value
          return (
            <button
              key={opt.value}
              type="button"
              onClick={() => onPick(def.key, opt.value)}
              className={`rounded-xl border px-3 py-2 text-left transition-colors ${
                active
                  ? 'border-white/25 bg-white/[0.10]'
                  : 'border-white/[0.07] bg-white/[0.02] hover:border-white/[0.14] hover:bg-white/[0.05]'
              }`}
            >
              <div className={`flex items-center justify-between gap-2 text-[12px] font-medium ${active ? 'text-ink' : 'text-ink-dim'}`}>
                <span className="truncate">{opt.label}</span>
                {active && <span className="shrink-0 text-[10px] text-ok">✓</span>}
              </div>
              {opt.note && (
                <div className="mt-0.5 text-[10px] leading-relaxed text-ink-faint">
                  {opt.note}
                </div>
              )}
            </button>
          )
        })}
      </div>
    </section>
  )
}

export default function LockWizard({
  state,
  onSaved,
}: {
  state: LockState
  onSaved: (next: LockState) => void
}) {
  const [locks, setLocks] = useState<Record<string, string>>(state.locks ?? {})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [missing, setMissing] = useState<string[]>([])

  // 前端本地同步判定：换模型/时长会立刻影响 D 锁是否必须
  const multi = useMemo(
    () => isMultiSegment(state.target_duration_s ?? 0, locks.model_version ?? ''),
    [state, locks.model_version],
  )

  const visible = useMemo(
    () => state.definitions.filter((d) => (d.multi_only ? multi : true)),
    [state.definitions, multi],
  )

  const required = useMemo(
    () =>
      state.definitions
        .filter((d) => d.required || (d.multi_only && multi))
        .map((d) => d.key),
    [state.definitions, multi],
  )

  const pending = required.filter((k) => !locks[k])
  const doneCount = required.length - pending.length

  const pick = (key: string, value: string) => {
    setLocks((prev) => ({ ...prev, [key]: value }))
    setMissing([])
    setError(null)
  }

  const submit = async () => {
    setSaving(true)
    setError(null)
    setMissing([])
    try {
      const next = await api.put<LockState>(`/projects/${state.project_id}/locks`, {
        locks,
      })
      onSaved(next)
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message)
        const detail = err.detail as { missing?: { key: string }[] } | undefined
        if (detail?.missing) setMissing(detail.missing.map((m) => m.key))
      } else {
        setError('提交失败，请检查网络')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-3">
      {multi && (
        <div className="flex items-start gap-2 rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2.5 text-[11px] leading-relaxed text-ink-dim">
          <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
          <span>
            <span className="font-medium text-ink">判定为多段任务</span>
            ：{state.target_duration_s}s ÷ {state.segment_max_seconds ?? '—'}s =
            {state.segment_max_seconds
              ? (state.target_duration_s / state.segment_max_seconds).toFixed(1)
              : '—'}{' '}
            段。因此 D 锁（段缝衔接）必填 —— 这是立项锁，不能推到分镜阶段再补。
          </span>
        </div>
      )}

      {visible.map((def) => (
        <LockCard
          key={def.key}
          def={def}
          value={locks[def.key]}
          highlighted={missing.includes(def.key)}
          onPick={pick}
        />
      ))}

      {error && (
        <div className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
          {error}
          {missing.length > 0 && (
            <div className="mt-1 text-ink-dim">
              还缺：{missing.join('、')}
            </div>
          )}
        </div>
      )}

      <div className="sticky bottom-0 -mx-1 flex items-center gap-3 border-t border-border bg-canvas/95 px-1 py-3 backdrop-blur">
        <div className="text-xs text-ink-dim">
          已锁 <span className="font-mono text-ink">{doneCount}</span> / {required.length}
          {pending.length > 0 && (
            <span className="ml-2 text-ink-faint">缺 {pending.length} 项</span>
          )}
        </div>
        <button
          className="btn-primary ml-auto"
          onClick={() => void submit()}
          disabled={saving || pending.length > 0}
          title={pending.length > 0 ? '七道锁未齐，不能提交' : ''}
        >
          {saving ? '锁定中…' : state.project_status === 'locked' ? '更新锁（升版本）' : '提交并锁定'}
        </button>
      </div>
    </div>
  )
}
