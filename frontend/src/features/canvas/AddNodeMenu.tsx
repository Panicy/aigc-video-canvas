/** 「添加节点」弹出菜单：对齐 liblib 的 + 号节点面板。 */

import { useEffect, useRef, useState } from 'react'

import { Icon, type IconName } from './icons'
import { useDismiss } from './nodes/PromptPanel'

export type AddNodeMenuProps = {
  /** 点击后关闭菜单 */
  onClose: () => void
  /** 创建某类节点 */
  onCreate: (kind: string, patch?: Record<string, unknown>) => void
  /** 上传本地文件（工程 JSON） */
  onUpload: () => void
  /** 打开资产库（生成历史） */
  onPickFromAssets: () => void
  /** 未接入的类型：提示一下 */
  onSoon: (label: string) => void
  /** 传入则在 (x,y) 处弹出（双击画布场景）；不传则锚定底部中央 */
  pos?: { x: number; y: number }
}

type MenuRow = {
  key: string
  label: string
  icon: IconName
  badge?: 'NEW' | 'Beta'
  chevron?: boolean
  /** 映射到真实节点类型；null = 敬请期待 */
  kind: string | null
  /** 创建时顺带写进 data 的字段 */
  patch?: Record<string, unknown>
}

const NODE_ROWS: MenuRow[] = [
  { key: 'text', label: '文本', icon: 'text', kind: 'text' },
  { key: 'script', label: '脚本', icon: 'script', kind: 'text', chevron: true, patch: { title: '剧本', source: 'manual' } },
  { key: 'image', label: '图片', icon: 'image', kind: 'image' },
  { key: 'video', label: '视频', icon: 'video', kind: 'video', badge: 'NEW' },
  { key: 'director', label: '合成', icon: 'clapper', kind: 'compose', badge: 'NEW' },
  { key: 'smartcut', label: '智能剪辑', icon: 'wand', kind: null, badge: 'Beta' },
  { key: 'audio', label: '音频', icon: 'audio', kind: null },
]

const RESOURCE_ROWS: MenuRow[] = [
  { key: 'upload', label: '上传', icon: 'upload', kind: '__upload__' },
  { key: 'history', label: '从生成历史选择', icon: 'history', kind: '__assets__' },
]

function Badge({ kind }: { kind: 'NEW' | 'Beta' }) {
  return (
    <span
      className={`rounded px-1 py-[1px] text-[8px] font-medium leading-none ${
        kind === 'NEW' ? 'bg-accent/15 text-accent' : 'bg-white/[0.12] text-ink-dim'
      }`}
    >
      {kind}
    </span>
  )
}

function Row({ row, onPick }: { row: MenuRow; onPick: (row: MenuRow) => void }) {
  return (
    <button
      className="group flex w-full items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-left transition-colors hover:bg-white/[0.07] focus:outline-none focus-visible:bg-white/[0.07]"
      onClick={() => onPick(row)}
    >
      <Icon name={row.icon} className="h-[15px] w-[15px] shrink-0 text-ink-dim transition-colors group-hover:text-ink" />
      <span className="text-[12.5px] leading-none text-ink">{row.label}</span>
      {row.badge && <Badge kind={row.badge} />}
      {row.chevron && (
        <Icon name="chevronRight" className="ml-auto h-3.5 w-3.5 shrink-0 text-ink-faint" />
      )}
    </button>
  )
}

export default function AddNodeMenu({
  onClose,
  onCreate,
  onUpload,
  onPickFromAssets,
  onSoon,
  pos,
}: AddNodeMenuProps) {
  const [q, setQ] = useState('')
  const [searching, setSearching] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  // 点外部即关闭，避免浮层残留拦住后续画布操作
  const ref = useDismiss<HTMLDivElement>(true, onClose)

  // 双击打开时浏览器会把菜单里的文字选中（一片蓝底）——开面板先清空选区，并禁止选中文字
  useEffect(() => {
    window.getSelection?.()?.removeAllRanges()
  }, [])

  useEffect(() => {
    if (searching) inputRef.current?.focus()
  }, [searching])

  // Esc 关闭菜单（搜索框内 Esc 先退出搜索）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      if (searching) {
        setQ('')
        setSearching(false)
      } else {
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [searching, onClose])

  const pick = (row: MenuRow) => {
    if (row.kind === '__upload__') {
      onUpload()
    } else if (row.kind === '__assets__') {
      onPickFromAssets()
    } else if (row.kind) {
      onCreate(row.kind, row.patch)
    } else {
      onSoon(row.label)
    }
    onClose()
  }

  const kw = q.trim()
  const filter = (rows: MenuRow[]) => (kw ? rows.filter((r) => r.label.includes(kw)) : rows)
  const nodeRows = filter(NODE_ROWS)
  const resRows = filter(RESOURCE_ROWS)

  return (
    <div
      ref={ref}
      className={`z-40 w-[240px] select-none overflow-hidden rounded-2xl bg-[#1c1c1c]/97 shadow-[0_18px_50px_rgba(0,0,0,0.6)] backdrop-blur anim-pop ${
        pos ? 'fixed' : 'absolute bottom-[68px] left-1/2 -translate-x-1/2'
      }`}
      style={pos ? { left: pos.x, top: pos.y } : undefined}
      onMouseDown={(e) => {
        // 避免双击的第二下把文字选中（输入框除外，否则搜不了字）
        if ((e.target as HTMLElement).tagName !== 'INPUT') e.preventDefault()
      }}
      onDoubleClick={(e) => e.stopPropagation()}
      onContextMenu={(e) => e.stopPropagation()}
    >
      {/* 标题 + 搜索 */}
      <div className="flex h-9 items-center gap-2 px-3.5">
        {searching ? (
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜索节点"
            className="h-6 min-w-0 flex-1 select-text bg-transparent text-[12px] text-ink outline-none placeholder:text-ink-faint"
          />
        ) : (
          <span className="text-[12px] text-ink-dim">添加节点</span>
        )}
        <button
          className="ml-auto flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-ink-faint transition-colors hover:bg-white/[0.07] hover:text-ink focus:outline-none"
          title={searching ? '关闭搜索' : '搜索节点'}
          onClick={() => {
            if (searching) {
              setQ('')
              setSearching(false)
            } else {
              setSearching(true)
            }
          }}
        >
          <Icon name={searching ? 'close' : 'search'} className="h-[14px] w-[14px]" />
        </button>
      </div>

      <div className="px-2 pb-2">
        {nodeRows.map((r) => (
          <Row key={r.key} row={r} onPick={pick} />
        ))}
        {resRows.length > 0 && (
          <>
            <div className="mx-2 my-1.5 border-t border-white/[0.07]" />
            {resRows.map((r) => (
              <Row key={r.key} row={r} onPick={pick} />
            ))}
          </>
        )}
        {nodeRows.length === 0 && resRows.length === 0 && (
          <p className="px-2.5 py-3 text-center text-[11px] text-ink-faint">没有匹配的节点</p>
        )}
      </div>
    </div>
  )
}
