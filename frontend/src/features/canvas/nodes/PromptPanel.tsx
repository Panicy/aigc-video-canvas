/** 提示词面板：liblib 节点下方那块「 pills + 输入框 + 参数行 」。 */

import { useEffect, useRef, useState, type ReactNode } from 'react'

import { Icon, RatioGlyph, type IconName } from '../icons'

/** 点外面关闭：打开当次的那一下鼠标不能算，故延迟一帧再挂监听 */
export function useDismiss<T extends HTMLElement>(open: boolean, close: () => void) {
  const ref = useRef<T>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) close()
    }
    const t = window.setTimeout(() => document.addEventListener('mousedown', onDown), 0)
    return () => {
      window.clearTimeout(t)
      document.removeEventListener('mousedown', onDown)
    }
  }, [open, close])
  return ref
}

/** 深色下拉小芯片：模型 / 比例 / 画质 / 张数 都长这样 */
export function DropChip({
  label,
  menu,
  align = 'left',
  width = 200,
  title,
  icon,
  active,
}: {
  label: ReactNode
  menu: (close: () => void) => ReactNode
  align?: 'left' | 'right'
  width?: number
  title?: string
  icon?: IconName
  active?: boolean
}) {
  const [open, setOpen] = useState(false)
  const ref = useDismiss<HTMLDivElement>(open, () => setOpen(false))
  return (
    <div className="relative" ref={ref}>
      <button
        className="nodrag flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-lg bg-white/[0.06] px-2 text-[11px] text-ink-dim transition-colors hover:bg-white/[0.1] hover:text-ink"
        onClick={() => setOpen((v) => !v)}
        title={title}
      >
        {icon && <Icon name={icon} className="h-3.5 w-3.5 shrink-0" />}
        <span className="truncate">{label}</span>
        {active && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />}
        <Icon name="chevronDown" className="h-3 w-3 shrink-0 text-ink-faint" />
      </button>
      {open && (
        <div
          className={`absolute bottom-full z-50 mb-1.5 overflow-hidden rounded-xl bg-[#212121] p-1.5 shadow-[0_16px_44px_rgba(0,0,0,0.65)] ${
            align === 'right' ? 'right-0' : 'left-0'
          }`}
          style={{ width }}
        >
          {menu(() => setOpen(false))}
        </div>
      )}
    </div>
  )
}

/** 下拉菜单里的一行 */
export function MenuItem({
  icon,
  iconClass,
  label,
  extra,
  selected,
  onClick,
}: {
  icon?: ReactNode
  iconClass?: string
  label: ReactNode
  extra?: ReactNode
  selected?: boolean
  onClick: () => void
}) {
  return (
    <button
      className="nodrag flex w-full items-center gap-2 rounded-lg px-2 py-[7px] text-left transition-colors hover:bg-white/[0.07]"
      onClick={onClick}
    >
      {icon && <span className={`shrink-0 ${iconClass ?? 'text-ink-dim'}`}>{icon}</span>}
      <span className={`truncate text-[12px] ${selected ? 'text-ink' : 'text-ink-dim'}`}>{label}</span>
      {extra}
      {selected && <Icon name="check" className="ml-auto h-3.5 w-3.5 shrink-0 text-accent" />}
    </button>
  )
}

/** 比例选择框（弹窗里那个带形状示意的小方块） */
export function RatioBox({
  label,
  glyph,
  selected,
  onClick,
}: {
  label: string
  glyph: ReactNode
  selected: boolean
  onClick: () => void
}) {
  return (
    <button
      className={`nodrag flex h-[46px] flex-col items-center justify-center gap-1 rounded-lg transition-colors ${
        selected
          ? 'bg-white text-black'
          : 'bg-white/[0.05] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
      }`}
      onClick={onClick}
    >
      <span className="flex h-3 items-center justify-center">{glyph}</span>
      <span className="text-[10px] leading-none">{label}</span>
    </button>
  )
}

/** 小开关 */
export function Toggle({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      className={`nodrag relative h-[18px] w-8 shrink-0 rounded-full transition-colors ${
        on ? 'bg-accent' : 'bg-white/[0.14]'
      }`}
      onClick={() => onChange(!on)}
    >
      <span
        className={`absolute top-[2px] h-[14px] w-[14px] rounded-full bg-white shadow transition-all ${
          on ? 'left-[16px]' : 'left-[2px]'
        }`}
      />
    </button>
  )
}

/* ---------------- 视频模型下拉 ---------------- */

export type VideoModel = {
  id: string
  name: string
  dur: string
  vip?: boolean
  backend: string
}

export const VIDEO_MODELS: VideoModel[] = [
  { id: 'seedance-2.5', name: 'Seedance 2.5', dur: '2min', backend: 'MiniMax-H3' },
  { id: 'seedance-2.5-sample', name: 'Seedance 2.5（样片模式）', dur: '1min', backend: 'minimax-h3-lite' },
  { id: 'seedance-2.0-vip', name: 'Seedance 2.0 VIP', dur: '2min', vip: true, backend: 'MiniMax-H3' },
  { id: 'kling-4.0', name: 'Kling 4.0', dur: '3min', vip: true, backend: 'MiniMax-H3' },
  { id: 'wan-3.0', name: 'Wan 3.0', dur: '3min', vip: true, backend: 'MiniMax-H3' },
  { id: 'wan-3.0-prime', name: 'Wan 3.0 Prime', dur: '1min', vip: true, backend: 'MiniMax-H3' },
  { id: 'minimax-h3', name: 'Minimax H3', dur: '2min', backend: 'MiniMax-H3' },
]

export function ModelMenu({
  value,
  onPick,
}: {
  value: string
  onPick: (m: VideoModel) => void
}) {
  return (
    <div className="w-[248px]">
      {VIDEO_MODELS.map((m) => (
        <MenuItem
          key={m.id}
          selected={m.id === value}
          icon={<Icon name="chart" className="h-3.5 w-3.5" />}
          label={m.name}
          extra={
            <>
              {m.vip && <Icon name="diamond" className="h-3 w-3 shrink-0 text-accent" />}
              <span className="ml-auto shrink-0 rounded-md bg-white/[0.09] px-1.5 py-0.5 text-[10px] text-ink-dim">
                {m.dur}
              </span>
            </>
          }
          onClick={() => onPick(m)}
        />
      ))}
    </div>
  )
}

/* ---------------- 视频参数弹窗 ---------------- */

const RATIOS: { value: string; label: string; w: number; h: number }[] = [
  { value: 'adaptive', label: 'Auto', w: 14, h: 11 },
  { value: '16:9', label: '16:9', w: 16, h: 9 },
  { value: '4:3', label: '4:3', w: 14, h: 10.5 },
  { value: '1:1', label: '1:1', w: 11, h: 11 },
  { value: '3:4', label: '3:4', w: 10.5, h: 14 },
  { value: '9:16', label: '9:16', w: 9, h: 16 },
  { value: '21:9', label: '21:9', w: 18, h: 8 },
]

/** 清晰度展示名：后端 768P 在前端按 liblib 口径显示 720P */
export function resLabel(res: string): string {
  return res === '768P' ? '720P' : res
}

export function VideoSettingsMenu({
  ratio,
  resolution,
  duration,
  muteAudio,
  compliance,
  resolutions = ['480P', '768P', '1080P', '2K', '4K'],
  onRatio,
  onResolution,
  onDuration,
  onMute,
  onCompliance,
}: {
  ratio: string
  resolution: string
  duration: number
  muteAudio: boolean
  compliance: boolean
  /** 由后端 meta 提供，缺省用平台支持的 5 档 */
  resolutions?: string[]
  onRatio: (v: string) => void
  onResolution: (v: string) => void
  onDuration: (v: number) => void
  onMute: (v: boolean) => void
  onCompliance: (v: boolean) => void
}) {
  const durations = Array.from({ length: 12 }, (_, index) => index + 4)
  return (
    <div className="w-[320px] p-3">
      <div className="mb-1.5 text-[11px] text-ink-faint">比例</div>
      <div className="grid grid-cols-4 gap-1.5">
        {RATIOS.map((r) => (
          <RatioBox
            key={r.value}
            label={r.label}
            selected={r.value === ratio}
            glyph={<RatioGlyph w={r.w} h={r.h} />}
            onClick={() => onRatio(r.value)}
          />
        ))}
      </div>

      <div className="mb-1.5 mt-3.5 text-[11px] text-ink-faint">清晰度</div>
      <div className="flex gap-1.5">
        {resolutions.map((r) => (
          <button
            key={r}
            className={`nodrag h-7 flex-1 rounded-lg text-[11px] transition-colors ${
              r === resolution
                ? 'bg-white font-medium text-black'
                : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
            }`}
            onClick={() => onResolution(r)}
          >
            {resLabel(r)}
          </button>
        ))}
      </div>

      <div className="mb-1 mt-3.5 flex items-center justify-between">
        <span className="text-[11px] text-ink-faint">视频时长</span>
        <span className="text-[11px] text-ink">{duration} s</span>
      </div>
      <p className="mb-1.5 flex items-center gap-1 text-[10px] leading-relaxed text-ink-faint">
        <Icon name="help" className="h-3 w-3 shrink-0" />
        因剧情和画面设计，实际时长可能有差异
      </p>
      <div className="grid grid-cols-7 gap-1">
        {durations.map((value) => (
          <button
            key={value}
            className={`nodrag h-7 rounded-lg text-[10px] transition-colors ${
              value === duration
                ? 'bg-white font-medium text-black'
                : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
            }`}
            onClick={() => onDuration(value)}
          >
            {value}s
          </button>
        ))}
      </div>

      <div className="mt-3.5 flex items-center justify-between">
        <span className="text-[11px] text-ink-faint">生成音频</span>
        <div className="flex gap-1.5">
          <button
            className={`nodrag h-7 w-14 rounded-lg text-[11px] transition-colors ${
              !muteAudio ? 'bg-white font-medium text-black' : 'bg-white/[0.06] text-ink-dim hover:text-ink'
            }`}
            onClick={() => onMute(false)}
          >
            开启
          </button>
          <button
            className={`nodrag h-7 w-14 rounded-lg text-[11px] transition-colors ${
              muteAudio ? 'bg-white font-medium text-black' : 'bg-white/[0.06] text-ink-dim hover:text-ink'
            }`}
            onClick={() => onMute(true)}
          >
            关闭
          </button>
        </div>
      </div>

      <div className="mt-3.5 flex items-center justify-between">
        <span className="text-[11px] text-ink-faint">Seedance合规校验</span>
        <Toggle on={compliance} onChange={onCompliance} />
      </div>
      <p className="mt-1 flex items-center gap-1 text-[10px] text-ink-faint">
        真人自动校验
        <Icon name="help" className="h-3 w-3" />
      </p>
    </div>
  )
}

/* ---------------- 面板主体 ---------------- */

export function PromptPanel({
  pills,
  value,
  onChange,
  placeholder,
  footer,
  points,
  onSubmit,
  status,
  onExpand,
  bare,
}: {
  pills: { icon: IconName; label: string; onClick?: () => void }[]
  value: string
  onChange: (v: string) => void
  placeholder: string
  footer: ReactNode
  points: number
  onSubmit: () => void
  submitting?: boolean
  status?: string
  onExpand?: () => void
  /** 不套独立外壳，作为节点卡片内的一个分区（与卡片合并为一个整体） */
  bare?: boolean
}) {
  const running = ['queued', 'submitted', 'running'].includes(status ?? '')
  const inner = (
    <>
      {/* pills 行 */}
      <div className="mb-2 flex items-center gap-1.5">
        {pills.map((p) => (
          <button
            key={p.label}
            className="flex h-[26px] shrink-0 items-center gap-1 whitespace-nowrap rounded-full bg-white/[0.06] px-2 text-[10.5px] text-ink-dim transition-colors hover:bg-white/[0.12] hover:text-ink"
            onClick={p.onClick}
          >
            <Icon name={p.icon} className="h-3.5 w-3.5" />
            {p.label}
          </button>
        ))}
        {onExpand && (
          <button
            className="ml-auto text-ink-faint transition-colors hover:text-ink"
            title="展开编辑"
            onClick={onExpand}
          >
            <Icon name="expand" className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      <textarea
        className="nowheel w-full resize-none bg-transparent px-0.5 text-[12px] leading-relaxed text-ink outline-none placeholder:text-ink-faint"
        rows={3}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
      />

      {/* 参数行：一行放下所有操作，不折行 */}
      <div className="mt-1.5 flex flex-nowrap items-center gap-1.5">
        {footer}
        <div className="ml-auto flex items-center gap-1.5">
          <button className="nodrag flex h-7 w-7 items-center justify-center rounded-lg bg-white/[0.06] text-ink-dim transition-colors hover:bg-white/[0.12] hover:text-ink" title="提示词翻译">
            <Icon name="lang" className="h-3.5 w-3.5" />
          </button>
          <button className="nodrag flex h-7 w-7 items-center justify-center rounded-lg bg-white/[0.06] text-ink-dim transition-colors hover:bg-white/[0.12] hover:text-ink" title="插入引用">
            <Icon name="link" className="h-3.5 w-3.5" />
          </button>
          {points > 0 && (
            <span className="flex items-center gap-0.5 text-[11px] text-accent" title="预计消耗积分">
              <Icon name="send" className="h-3 w-3" />
              {points.toLocaleString()}
            </span>
          )}
          <button
            className="nodrag flex h-7 w-7 items-center justify-center rounded-full bg-white text-black transition-transform hover:scale-105 disabled:opacity-40 disabled:hover:scale-100"
            disabled={running || !value.trim()}
            onClick={onSubmit}
            title={running ? '生成中' : '开始生成'}
          >
            <Icon name="send" className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </>
  )
  if (bare) return <div className="nodrag nowheel">{inner}</div>
  return (
    <div className="nodrag nowheel mt-2 rounded-xl bg-[#1b1b1b] p-3.5 shadow-[0_10px_30px_rgba(0,0,0,0.45)] anim-pop">
      {inner}
    </div>
  )
}
