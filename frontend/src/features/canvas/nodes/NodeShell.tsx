/** 节点外壳：统一标题栏、端口、状态与问题标记。 */

import type { ReactNode } from 'react'
import { Handle, Position } from '@xyflow/react'

import type { DataType } from '../types'

export const TYPE_COLOR: Record<DataType, string> = {
  STRING: '#60a5fa',
  IMAGE: '#34d399',
  VIDEO: '#fbbf24',
  AUDIO: '#f472b6',
  FILE: '#a3a3a3',
}

export const STATUS_TONE: Record<string, string> = {
  idle: 'bg-ink-faint/50',
  queued: 'bg-accent animate-pulse',
  submitted: 'bg-accent animate-pulse',
  running: 'bg-accent animate-pulse',
  succeeded: 'bg-ok',
  failed: 'bg-bad',
  cancelled: 'bg-warn',
}

export function Port({
  type,
  outputs,
}: {
  type: DataType[]
  outputs: DataType[]
}) {
  // 端口沿用 liblib 的灰色「+」样式，垂直中心对齐卡片（标题在卡片外，故下移）
  const offset = { top: 'calc(50% + 9px)' }
  return (
    <>
      {type.length > 0 && (
        <Handle type="target" position={Position.Left} id="in" className="port-plus" style={offset} />
      )}
      {outputs.length > 0 && (
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          className="port-plus"
          style={offset}
        />
      )}
    </>
  )
}

export function NodeShell({
  title,
  badge,
  color,
  selected,
  status,
  issues,
  width,
  children,
  toolbar,
  hideDot,
}: {
  title: ReactNode
  badge?: ReactNode
  color: string
  selected?: boolean
  status?: string
  issues?: string[]
  width: number
  children: ReactNode
  toolbar?: ReactNode
  /** liblib 复刻节点标题自带图标，不用色点 */
  hideDot?: boolean
}) {
  const hasIssues = (issues?.length ?? 0) > 0
  return (
    <div style={{ width }}>
      {/* 标题在卡片外，liblib 的做法 */}
      <div className="mb-1 flex items-center gap-1.5 px-0.5 text-[11px] leading-4 text-ink-dim">
        {!hideDot && (
          <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: color }} />
        )}
        <span className="truncate text-ink/90">{title}</span>
        {badge}
        <div className="ml-auto flex shrink-0 items-center gap-1">
          {status && (
            <span className={`h-1.5 w-1.5 rounded-full ${STATUS_TONE[status] ?? STATUS_TONE.idle}`} />
          )}
          {toolbar}
        </div>
      </div>

      <div
        className={`node-card overflow-hidden rounded-xl bg-[#1b1b1b] shadow-[0_10px_30px_rgba(0,0,0,0.5)] ${
          !selected && hasIssues ? 'ring-1 ring-warn/40' : ''
        }`}
      >
        {hasIssues && (
          <div className="border-b border-warn/25 bg-warn/[0.08] px-2.5 py-1 text-[9px] leading-relaxed text-warn">
            {issues!.slice(0, 2).map((i, idx) => (
              <div key={`${idx}-${i.slice(0, 12)}`} className="truncate" title={i}>
                {i}
              </div>
            ))}
          </div>
        )}

        <div className="p-2.5">{children}</div>
      </div>
    </div>
  )
}

/** 分段按钮组：一眼看全所有可选项，比下拉少一次点击 */
export function SegButtons<T extends string | number>({
  options,
  value,
  onChange,
  label,
  format,
  disabled,
}: {
  options: readonly T[]
  value: T
  onChange: (v: T) => void
  label?: string
  format?: (v: T) => string
  disabled?: boolean
}) {
  return (
    <div>
      {label && <div className="mb-0.5 text-[9px] text-ink-faint">{label}</div>}
      <div className="flex flex-wrap gap-[3px]">
        {options.map((o) => (
          <button
            key={String(o)}
            disabled={disabled}
            onClick={() => onChange(o)}
            className={`nodrag rounded-md px-1.5 py-[2px] text-[9px] transition-colors disabled:opacity-40 ${
              o === value
                ? 'bg-white font-medium text-black'
                : 'bg-white/[0.06] text-ink-dim hover:bg-white/10 hover:text-ink'
            }`}
          >
            {format ? format(o) : String(o)}
          </button>
        ))}
      </div>
    </div>
  )
}
