/** 左侧节点面板：默认收起为一个小「+」把手，点开才展开完整面板。 */

import { useState } from 'react'

import { Icon, type IconName } from './icons'

type RailItem = {
  key: string
  label: string
  icon: IconName
  badge?: 'NEW' | 'Beta'
  /** null = 未接入（点击提示敬请期待） */
  kind: string | null
  patch?: Record<string, unknown>
}

const NODE_ITEMS: RailItem[] = [
  { key: 'text', label: '文本', icon: 'text', kind: 'text' },
  { key: 'image', label: '图片', icon: 'image', kind: 'image', badge: 'NEW' },
  { key: 'video', label: '视频', icon: 'video', kind: 'video' },
  { key: 'director', label: '合成', icon: 'clapper', kind: 'compose', badge: 'NEW' },
  { key: 'smartcut', label: '智能剪辑', icon: 'wand', kind: null, badge: 'Beta' },
  { key: 'audio', label: '音频', icon: 'audio', kind: null },
]

const RESOURCE_ITEMS: RailItem[] = [
  { key: 'upload', label: '上传', icon: 'upload', kind: '__upload__' },
  { key: 'assets', label: '资产库', icon: 'folder', kind: '__assets__' },
]

function Badge({ kind }: { kind: 'NEW' | 'Beta' }) {
  return (
    <span
      className={`ml-auto rounded px-1 py-[1px] text-[8px] font-medium leading-none ${
        kind === 'NEW' ? 'bg-accent/15 text-accent' : 'bg-white/[0.12] text-ink-dim'
      }`}
    >
      {kind}
    </span>
  )
}

export default function NodeRail({
  onAdd,
  onUpload,
  onAssets,
  onSoon,
}: {
  onAdd: (kind: string, patch?: Record<string, unknown>) => void
  onUpload: () => void
  onAssets: () => void
  onSoon: (label: string) => void
}) {
  const [open, setOpen] = useState(false)

  const pick = (it: RailItem) => {
    if (it.kind === '__upload__') onUpload()
    else if (it.kind === '__assets__') onAssets()
    else if (it.kind) onAdd(it.kind, it.patch)
    else onSoon(it.label)
  }

  /* 收起态：贴左的小把手 */
  if (!open) {
    return (
      <button
        className="absolute left-3 top-12 z-20 flex h-9 w-9 flex-col items-center justify-center gap-0.5 rounded-xl border border-white/[0.08] bg-[#1b1b1b]/95 text-ink-dim shadow-[0_10px_30px_rgba(0,0,0,0.5)] backdrop-blur transition-colors hover:text-ink"
        onClick={() => setOpen(true)}
        title="添加节点"
      >
        <span className="-mt-0.5 text-[15px] font-light leading-none">+</span>
        <span className="text-[8px] leading-none">节点</span>
      </button>
    )
  }

  /* 展开态 */
  return (
    <div className="absolute left-3 top-12 z-20">
      <div className="w-[148px] overflow-hidden rounded-2xl border border-white/[0.08] bg-[#1b1b1b]/95 shadow-[0_16px_44px_rgba(0,0,0,0.55)] backdrop-blur">
        <button
          className="flex w-full items-center gap-1.5 px-3 py-2.5 text-left"
          onClick={() => setOpen(false)}
        >
          <span className="h-1.5 w-1.5 rounded-full bg-accent" />
          <span className="text-[12px] font-medium text-ink">节点</span>
          <Icon name="close" className="ml-auto h-3.5 w-3.5 text-ink-faint" />
        </button>

        <div className="px-1.5 pb-1.5">
          {NODE_ITEMS.map((it) => {
            const disabled = it.kind === null
            return (
              <button
                key={it.key}
                disabled={disabled}
                onClick={() => pick(it)}
                className={`group flex w-full items-center gap-2.5 rounded-lg px-2 py-[7px] text-left transition-colors ${
                  disabled ? 'cursor-not-allowed opacity-45' : 'hover:bg-white/[0.07]'
                }`}
                title={disabled ? `${it.label}（敬请期待）` : `添加${it.label}节点`}
              >
                <Icon
                  name={it.icon}
                  className={`h-[18px] w-[18px] shrink-0 ${
                    disabled ? 'text-ink-faint' : 'text-ink-dim group-hover:text-ink'
                  }`}
                />
                <span className={`text-[12.5px] ${disabled ? 'text-ink-faint' : 'text-ink'}`}>
                  {it.label}
                </span>
                {it.badge && <Badge kind={it.badge} />}
              </button>
            )
          })}

          <div className="mx-2 my-1.5 border-t border-white/[0.07]" />

          {RESOURCE_ITEMS.map((it) => (
            <button
              key={it.key}
              onClick={() => pick(it)}
              className="group flex w-full items-center gap-2.5 rounded-lg px-2 py-[7px] text-left transition-colors hover:bg-white/[0.07]"
            >
              <Icon
                name={it.icon}
                className="h-[18px] w-[18px] shrink-0 text-ink-dim group-hover:text-ink"
              />
              <span className="text-[12.5px] text-ink">{it.label}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
