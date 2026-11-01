/** 多选态 UI：顶部胶囊工具栏 + 虚线分组框 + 连线「+」弹出的引用菜单。 */

import { Icon, type IconName } from './icons'
import { useDismiss } from './nodes/PromptPanel'

/* ---------------- 顶部多选工具栏 ---------------- */

function BarBtn({
  icon,
  label,
  onClick,
  title,
}: {
  icon?: IconName
  label?: string
  onClick: () => void
  title?: string
}) {
  return (
    <button
      className="nodrag flex h-8 items-center gap-1.5 rounded-full px-2.5 text-[12px] text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
      onClick={onClick}
      title={title ?? label}
    >
      {icon && <Icon name={icon} className="h-4 w-4 shrink-0" />}
      {label && <span className="whitespace-nowrap">{label}</span>}
    </button>
  )
}

export function SelectionToolbar({
  onCreateNode,
  onSaveAssets,
  onDuplicate,
  onDownload,
  onChat,
  onSkill,
  onGroupToast,
}: {
  onCreateNode: () => void
  onSaveAssets: () => void
  onDuplicate: () => void
  onDownload: () => void
  onChat: () => void
  onSkill: () => void
  onGroupToast: () => void
}) {
  return (
    <div className="pointer-events-auto flex items-center gap-0.5 rounded-full bg-[#1c1c1c]/96 px-1.5 py-1 shadow-[0_16px_44px_rgba(0,0,0,0.55)] backdrop-blur anim-pop">
      <button
        className="nodrag flex h-8 w-8 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
        title="视图"
      >
        <Icon name="grid" className="h-4 w-4" />
      </button>
      <BarBtn icon="plus" label="新建节点" onClick={onCreateNode} />
      <BarBtn icon="folder" label="保存到资产" onClick={onSaveAssets} />
      <BarBtn icon="copy" label="创建副本" onClick={onDuplicate} />
      <BarBtn icon="group" label="打组" onClick={onGroupToast} />
      <BarBtn icon="download" onClick={onDownload} title="下载" />
      <BarBtn icon="chat" label="添加到Chat" onClick={onChat} />
      <BarBtn icon="skill" label="创建为Skill" onClick={onSkill} />
    </div>
  )
}

/* ---------------- 虚线分组框 ---------------- */

export function GroupFrame({
  x,
  y,
  w,
  h,
  pad = 26,
}: {
  /** 屏幕坐标（不是 flow 坐标）：直接画在视口上，避免被画布容器裁剪 */
  x: number
  y: number
  w: number
  h: number
  pad?: number
}) {
  return (
    <div
      className="pointer-events-none fixed z-20 border-dashed border-white/55 bg-white/[0.025]"
      style={{
        left: x - pad,
        top: y - pad,
        width: w + pad * 2,
        height: h + pad * 2,
        borderRadius: 20,
        borderWidth: 1.5,
      }}
    />
  )
}

/* ---------------- 连线「+」引用菜单 ---------------- */

const REF_ITEMS: { key: string; label: string; icon: IconName; kind: string | null; patch?: Record<string, unknown> }[] = [
  { key: 'text', label: '文本生成', icon: 'text', kind: 'text' },
  { key: 'image', label: '图片生成', icon: 'image', kind: 'image' },
  { key: 'video', label: '视频生成', icon: 'video', kind: 'video' },
  { key: 'smartcut', label: '智能剪辑', icon: 'wand', kind: null },
  { key: 'audio', label: '音频', icon: 'audio', kind: null },
  { key: 'script', label: '脚本生成', icon: 'script', kind: 'text', patch: { title: '剧本', source: 'manual' } },
]

export function EdgePlusMenu({
  x,
  y,
  selectedCount,
  onPick,
  onClose,
}: {
  x: number
  y: number
  selectedCount: number
  onPick: (kind: string, patch?: Record<string, unknown>) => void
  onClose: () => void
}) {
  const ref = useDismiss<HTMLDivElement>(true, onClose)
  return (
    <div
      ref={ref}
      className="fixed z-50 w-[216px] overflow-hidden rounded-xl bg-[#212121] p-1.5 shadow-[0_16px_44px_rgba(0,0,0,0.65)] anim-fade"
      style={{ left: x + 14, top: y - 12 }}
    >
      <div className="px-2.5 pb-1.5 pt-1 text-[11px] text-ink-faint">
        引用选中的 {selectedCount} 个视频/图片节点
      </div>
      {REF_ITEMS.map((it) => (
        <button
          key={it.key}
          className="nodrag flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[7px] text-left transition-colors hover:bg-white/[0.07]"
          onClick={() => {
            if (it.kind) onPick(it.kind, it.patch)
            else onPick('', undefined)
            onClose()
          }}
        >
          <Icon name={it.icon} className="h-4 w-4 shrink-0 text-ink-dim" />
          <span className="text-[12.5px] text-ink">{it.label}</span>
        </button>
      ))}
    </div>
  )
}
