/** 节点右键菜单：资产 / 主体 / 下载 / 复制粘贴 / 删除。 */

import { useEffect, useRef } from 'react'

export type NodeMenuAction =
  | 'saveAsset'
  | 'createSubject'
  | 'download'
  | 'copy'
  | 'duplicate'
  | 'paste'
  | 'delete'
  | 'copyText'

type Item = {
  id: NodeMenuAction
  label: string
  shortcut?: string
  danger?: boolean
  /** 该项之前画一条分隔线 */
  divider?: boolean
  disabled?: boolean
}

export default function NodeContextMenu({
  x,
  y,
  canPaste,
  onAction,
  onClose,
}: {
  x: number
  y: number
  canPaste: boolean
  onAction: (a: NodeMenuAction) => void
  onClose: () => void
}) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose()
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    const t = window.setTimeout(() => document.addEventListener('mousedown', onDown), 0)
    document.addEventListener('keydown', onKey)
    return () => {
      window.clearTimeout(t)
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [onClose])

  const items: Item[] = [
    { id: 'saveAsset', label: '保存到我的资产' },
    { id: 'createSubject', label: '创建主体', divider: true },
    { id: 'download', label: '下载', divider: true },
    { id: 'copy', label: '复制节点', shortcut: '⌘C' },
    { id: 'duplicate', label: '创建副本', shortcut: '⌘D' },
    { id: 'paste', label: '粘贴', shortcut: '⌘V', disabled: !canPaste },
    { id: 'delete', label: '删除', shortcut: '⌘⌫', danger: true, divider: true },
    { id: 'copyText', label: '复制到剪贴板', divider: true },
  ]

  const left = Math.min(x, window.innerWidth - 250)
  const top = Math.min(y, window.innerHeight - 380)

  return (
    <div
      ref={ref}
      className="fixed z-50 w-[236px] overflow-hidden rounded-xl bg-[#1c1c1c]/97 p-1.5 shadow-[0_24px_60px_rgba(0,0,0,0.7)] backdrop-blur anim-fade"
      style={{ left, top }}
      onContextMenu={(e) => e.preventDefault()}
    >
      {items.map((it) => (
        <div key={it.id}>
          {it.divider && <div className="mx-1 my-1 border-t border-white/[0.07]" />}
          <button
            disabled={it.disabled}
            onClick={() => onAction(it.id)}
            className={`flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[12.5px] transition-colors ${
              it.disabled
                ? 'cursor-not-allowed text-ink-faint'
                : it.danger
                  ? 'text-bad/90 hover:bg-bad/10 hover:text-bad'
                  : 'text-ink-dim hover:bg-white/[0.08] hover:text-ink'
            }`}
          >
            <span className="min-w-0 flex-1 truncate">{it.label}</span>
            {it.shortcut && (
              <span className="shrink-0 font-mono text-[10px] text-ink-faint">{it.shortcut}</span>
            )}
          </button>
        </div>
      ))}
    </div>
  )
}
