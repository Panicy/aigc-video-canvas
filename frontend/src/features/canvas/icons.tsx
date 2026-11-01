/** 画布内用到的线性图标库（liblib 同款 24px 网格 / 1.5px 描边）。 */

import type { ReactNode } from 'react'

export type IconName =
  | 'text'
  | 'script'
  | 'image'
  | 'video'
  | 'clapper'
  | 'wand'
  | 'audio'
  | 'upload'
  | 'history'
  | 'search'
  | 'chevronRight'
  | 'chevronDown'
  | 'expand'
  | 'chart'
  | 'diamond'
  | 'lang'
  | 'link'
  | 'send'
  | 'group'
  | 'smile'
  | 'clock'
  | 'grid'
  | 'help'
  | 'copy'
  | 'download'
  | 'scissors'
  | 'chat'
  | 'skill'
  | 'pin'
  | 'palette'
  | 'role'
  | 'effect'
  | 'camera'
  | 'infinity'
  | 'folder'
  | 'check'
  | 'close'
  | 'shield'
  | 'plus'
  | 'cursor'
  | 'hand'
  | 'back'

/** 描边图标（fill=none） */
const STROKE: Partial<Record<IconName, ReactNode>> = {
  text: (
    <>
      <path d="M6 3h8l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z" />
      <path d="M14 3v4h4M9 12h6M9 16h6" />
    </>
  ),
  script: (
    <>
      <path d="M4 5.5A1.5 1.5 0 0 1 5.5 4h9A1.5 1.5 0 0 1 16 5.5v13a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 4 18.5v-13Z" />
      <path d="M7.5 9.5h5M7.5 13h3.5" />
    </>
  ),
  image: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2.5" />
      <circle cx="8.5" cy="9.5" r="1.6" />
      <path d="m4 17.5 4.7-4.2 3.4 2.9 3.2-2.6 4.7 4" />
    </>
  ),
  video: (
    <>
      <rect x="3" y="5" width="12" height="14" rx="2.5" />
      <path d="m15 10.8 6-3.4v9.2l-6-3.4" />
    </>
  ),
  clapper: (
    <>
      <path d="M3.5 9.5h17v9a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5v-9Z" />
      <path d="m3.5 9.5 17-4M8.6 5.5 6 9.5M14.9 3.7l-2.6 4M20.7 4.4l-2.6 4" />
    </>
  ),
  wand: (
    <>
      <path d="M4 20 15.2 8.8" />
      <path d="M14 4V2.2M14 8.6V6.8M9.2 6.6H7.4M20.6 6.6h-1.8M11.9 3.7 10.8 2.6M17.2 9l-1.1-1.1" />
    </>
  ),
  audio: (
    <>
      <path d="M4 10v4M8 6.5v11M12 9.5v5M16 5v14M20 10v4" />
    </>
  ),
  upload: (
    <>
      <path d="M12 15.5V4m0 0L8 8m4-4 4 4" />
      <path d="M4.5 15v4.5h15V15" />
    </>
  ),
  history: (
    <>
      <path d="M4 12a8 8 0 1 1 2.4 5.7" />
      <path d="M4 12V7.5M4 12h4.5" />
      <path d="M12 8v4.2l3 1.8" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4.5 4.5" />
    </>
  ),
  chevronRight: <path d="m9.5 5.5 6.5 6.5-6.5 6.5" />,
  chevronDown: <path d="m6 9.5 6 6 6-6" />,
  expand: (
    <>
      <path d="M14 4h6v6M20 4l-7.5 7.5" />
      <path d="M10 20H4v-6M4 20l7.5-7.5" />
    </>
  ),
  chart: (
    <>
      <path d="M5 19V11M10.5 19V5M16 19v-6" />
    </>
  ),
  diamond: <path d="M12 3.5 20.5 12 12 20.5 3.5 12 12 3.5Z" />,
  lang: (
    <>
      <path d="M4 6h9M8.5 4v2c0 4-2 7-4.5 8.5" />
      <path d="M6.5 10c1.5 2.5 3.8 4 6.5 4.5" />
      <path d="m13 20 4-10 4 10M14.4 17h5.2" />
    </>
  ),
  link: (
    <>
      <path d="M10 13a4 4 0 0 0 5.7.4l2.6-2.6a4 4 0 0 0-5.7-5.7l-1.3 1.3" />
      <path d="M14 11a4 4 0 0 0-5.7-.4L5.7 13.2a4 4 0 0 0 5.7 5.7l1.3-1.3" />
    </>
  ),
  group: (
    <>
      <circle cx="9" cy="8.5" r="3.2" />
      <path d="M3.5 19.5c0-3 2.5-5 5.5-5s5.5 2 5.5 5" />
      <path d="M16 5.6a3.2 3.2 0 0 1 0 6M17.5 14.8c1.8.7 3 2.3 3 4.7" />
    </>
  ),
  smile: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M8.5 14.5c1 1.2 2.2 1.8 3.5 1.8s2.5-.6 3.5-1.8" />
      <path d="M9 9.5h.01M15 9.5h.01" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 1.8" />
    </>
  ),
  grid: (
    <>
      <rect x="4" y="4" width="7" height="7" rx="1.5" />
      <rect x="13" y="4" width="7" height="7" rx="1.5" />
      <rect x="4" y="13" width="7" height="7" rx="1.5" />
      <rect x="13" y="13" width="7" height="7" rx="1.5" />
    </>
  ),
  help: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M9.8 9.5a2.3 2.3 0 0 1 4.4.8c0 1.5-2.2 2-2.2 3.2" />
      <path d="M12 17h.01" />
    </>
  ),
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5" />
    </>
  ),
  download: (
    <>
      <path d="M12 4v11m0 0 4.5-4.5M12 15l-4.5-4.5" />
      <path d="M5 17v2.5h14V17" />
    </>
  ),
  scissors: (
    <>
      <circle cx="6" cy="6.5" r="2.4" />
      <circle cx="6" cy="17.5" r="2.4" />
      <path d="M8.1 8 19 18M8.1 16 19 6" />
    </>
  ),
  chat: (
    <>
      <path d="M20 11.8c0 3.6-3.6 6.4-8 6.4-1 0-2-.15-2.9-.44L5 19.5l1.1-3.1A6.1 6.1 0 0 1 4 11.8C4 8.2 7.6 5.4 12 5.4s8 2.8 8 6.4Z" />
    </>
  ),
  skill: (
    <>
      <path d="M12 3.5 14 7l3.8.5-2.7 2.7.6 3.8-3.7-2-3.7 2 .6-3.8L6.1 7.5 10 7l2-3.5Z" />
      <path d="M8.5 20.5h7" />
    </>
  ),
  pin: (
    <>
      <path d="M9 3.5h6l-1 6 3.5 3.5H6.5L10 9.5 9 3.5Z" />
      <path d="M12 13.5V20.5" />
    </>
  ),
  palette: (
    <>
      <path d="M12 3.5a8.5 8.5 0 1 0 0 17c1.4 0 2-.9 2-1.8 0-1.4-1.2-1.7-1.2-3 0-1.1.9-2 2-2h1.6c2 0 3.6-1.5 3.6-3.7C20 6.6 16.4 3.5 12 3.5Z" />
      <path d="M7.5 10h.01M10 6.8h.01M14.5 7.5h.01" />
    </>
  ),
  role: (
    <>
      <circle cx="12" cy="8" r="3.8" />
      <path d="M5 20.3c0-3.9 3.1-6.3 7-6.3s7 2.4 7 6.3" />
    </>
  ),
  effect: (
    <>
      <path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" />
    </>
  ),
  camera: (
    <>
      <path d="M4 8.5A1.5 1.5 0 0 1 5.5 7h2L9 4.8h6L16.5 7h2A1.5 1.5 0 0 1 20 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5v-9Z" />
      <circle cx="12" cy="13" r="3.4" />
    </>
  ),
  infinity: (
    <>
      <circle cx="7.5" cy="12" r="4.2" />
      <circle cx="16.5" cy="12" r="4.2" />
    </>
  ),
  folder: (
    <>
      <path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4l2 2.5h8A1.5 1.5 0 0 1 20.5 10v7.5a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5v-10Z" />
    </>
  ),
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  shield: (
    <>
      <path d="M12 3l7 3v5c0 4.4-3 8.2-7 10-4-1.8-7-5.6-7-10V6l7-3Z" />
      <path d="m9 12 2 2 4-4" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  cursor: (
    <>
      <path d="m6 3 12.5 9.2-5.3 1.2-2.4 5.4L6 3Z" />
    </>
  ),
  hand: (
    <>
      <path d="M8.5 12.5V5.8a1.4 1.4 0 0 1 2.8 0v5.4" />
      <path d="M11.3 11V4.6a1.4 1.4 0 0 1 2.8 0V11" />
      <path d="M14.1 11.2V6.4a1.4 1.4 0 0 1 2.8 0v8.2a5.6 5.6 0 0 1-5.6 5.6h-.6a4.6 4.6 0 0 1-3.3-1.4L4 15.2" />
    </>
  ),
  back: (
    <>
      <path d="M20 12H4.5" />
      <path d="m10.5 5.5-6 6.5 6 6.5" />
    </>
  ),
}

/** 实心图标（fill=currentColor） */
const FILLED: Partial<Record<IconName | 'play', ReactNode>> = {
  send: <path d="M12 17.5 4.5 13.2a.9.9 0 0 1 0-1.6L12 7.5l7.5 4.1a.9.9 0 0 1 0 1.6L12 17.5Z" />,
  play: <path d="M9 6.4v11.2l9-5.6-9-5.6Z" />,
}

export function Icon({
  name,
  className = 'h-4 w-4',
  strokeWidth = 1.5,
}: {
  name: IconName | 'play'
  className?: string
  strokeWidth?: number
}) {
  const filled = name in FILLED
  return (
    <svg
      viewBox="0 0 24 24"
      fill={filled ? 'currentColor' : 'none'}
      stroke={filled ? 'none' : 'currentColor'}
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden
    >
      {filled ? FILLED[name as keyof typeof FILLED] : STROKE[name as IconName]}
    </svg>
  )
}

/** 比例小方框里的形状示意（宽:高） */
export function RatioGlyph({ w, h }: { w: number; h: number }) {
  return (
    <span
      className="inline-block rounded-[3px] border-[1.5px] border-current"
      style={{ width: w, height: h }}
    />
  )
}
