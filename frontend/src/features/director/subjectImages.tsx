/**
 * 设定图（角色 / 场景 / 道具）的出图能力 —— 剧本页内嵌使用。
 *
 * 落库口径：
 * - 生成任务 `target_kind='subject'`、`target_id=subjectId(kind, name)` —— 26 位稳定 id，
 *   同样的「类型+名字」永远是同一个 id，刷新页面不丢。
 * - 资产落库后回写 `anchor_code`（@CHR- / @SCN- / @PRP- 前缀）与 `role`
 *   （character / scene / prop），资产库就能按「角色/场景/道具」归类，
 *   素材接线单也能统计哪些槽位还是空的。
 *
 * 画幅口径复用画布的 `nodePresets.subjectAspect`（角色 16:9 / 场景 16:9 / 道具 1:1），
 * 前后端同一套，不另起一份。
 */

import type { Asset, AssetRole, GenerationTask } from '@/api/types'
import { subjectAspect } from '@/features/canvas/nodePresets'

/** 画幅口径来自画布的 nodePresets（角色 16:9 / 场景 16:9 / 道具 1:1），不另起一份 */
export { subjectAspect }

export type SubjectKind = 'character' | 'scene' | 'prop'

/** 资产角色：资产库筛选下拉里直接叫「角色 / 场景 / 道具」 */
export const SUBJECT_ROLE: Record<SubjectKind, AssetRole> = {
  character: 'character',
  scene: 'scene',
  prop: 'prop',
}

export const SUBJECT_LABEL: Record<SubjectKind, string> = {
  character: '角色',
  scene: '场景',
  prop: '道具',
}

const ANCHOR_PREFIX: Record<SubjectKind, string> = {
  character: '@CHR-',
  scene: '@SCN-',
  prop: '@PRP-',
}

/**
 * 设定项的稳定 id（26 位十六进制，对齐后端 CHAR(26)）。
 *
 * 用 FNV-1a 变体跑四轮拼出 32 位再截前 26 位：确定性、无依赖、同样的
 * 「kind:name」永远得到同一个 id，所以生成任务和资产能一一对上。
 */
export function subjectId(kind: SubjectKind, name: string): string {
  const s = `${kind}:${name}`
  let out = ''
  for (let seed = 0; seed < 4; seed++) {
    let h = (0x811c9dc5 ^ seed) >>> 0
    for (let i = 0; i < s.length; i++) {
      h = Math.imul(h ^ (s.charCodeAt(i) + seed), 0x01000193) >>> 0
    }
    out += h.toString(16).padStart(8, '0')
  }
  return out.slice(0, 26).toUpperCase()
}

/** 锚点码（后端 anchor_code 字段长 24）：@CHR-林小满 */
export function subjectAnchor(kind: SubjectKind, name: string): string {
  return `${ANCHOR_PREFIX[kind]}${name}`.slice(0, 24)
}

const RATIO_TEXT: Record<string, string> = {
  '1:1': '方形构图',
  '16:9': '横向构图',
  '9:16': '竖向构图',
  '4:3': '横幅构图',
  '3:4': '竖幅构图',
}

/** 设定图提示词：主体 + 类型专属构图描述 + 画幅 */
export function subjectPrompt(kind: SubjectKind, name: string, desc: string): string {
  const parts: string[] = []
  if (kind === 'character') {
    parts.push(
      `角色设定图：${name}`,
      '单人全身立绘，正面平视，中性灰背景，五官清晰，服装与配饰细节完整',
    )
  } else if (kind === 'scene') {
    parts.push(
      `场景设定图：${name}`,
      '环境全景，空镜无人物，空间布局清晰，景深层次分明，招牌与陈设可辨',
    )
  } else {
    parts.push(
      `道具设定图：${name}`,
      '单件静物特写，纯色背景，材质与磨损细节清晰',
    )
  }
  if (desc) parts.push(desc)
  const aspect = subjectAspect(kind)
  parts.push(RATIO_TEXT[aspect] ?? aspect)
  parts.push('写实电影质感，无字幕、无水印、无文字')
  return parts.join('。')
}

/**
 * 把资产包装成 GenerationTask 的形状，好复用现成的大图预览层。
 *
 * 资产本身没有「消耗点数 / 进度」这些字段，meta 里存着出图时的模型与提示词，
 * 这里把它们搬过去，预览层就能显示「用了什么模型、提示词是什么」。
 */
export function subjectTaskFromAsset(asset: Asset): GenerationTask {
  const meta = asset.meta ?? {}
  return {
    id: asset.id,
    project_id: asset.project_id,
    kind: 'image',
    provider: String(meta.provider ?? '—'),
    model: String(meta.model ?? '—'),
    status: 'succeeded',
    progress: 100,
    target_kind: asset.target_kind,
    target_id: asset.target_id,
    prompt: String(meta.prompt ?? ''),
    params: { aspect_ratio: String(meta.aspect_ratio ?? '') },
    ref_asset_ids: [],
    points_estimated: 0,
    points_reserved: 0,
    points_settled: 0,
    asset_id: asset.id,
    asset_url: asset.url,
    thumb_url: asset.thumb_url,
    error_code: null,
    error_message: null,
    attempt: 1,
    created_at: asset.created_at,
    finished_at: asset.created_at,
  }
}

/**
 * 设定图的缩略格：已有图可点开大图，没有就一个「出图」按钮。
 *
 * 上下排列的卡片里，图跟着卡片宽度走：16:9 铺满一行、1:1 是方格，
 * 画幅口径和画布上的设定参考图一致。
 */
export function SubjectImageCell({
  kind,
  name,
  asset,
  busy,
  busyLabel = '出图中',
  progress,
  error,
  reviewStatus,
  onGenerate,
  onPreview,
}: {
  kind: SubjectKind
  name: string
  asset?: Asset
  busy?: boolean
  /** 忙态文案：「写提示词」/「出图中」是两个阶段 */
  busyLabel?: string
  progress?: number
  /** 该卡片最近的出图失败信息（按 target_id 维护），空则无 */
  error?: string
  reviewStatus?: Asset['review_status']
  onGenerate: () => void
  onPreview: (asset: Asset) => void
}) {
  const aspect = subjectAspect(kind)
  const width = aspect === '1:1' ? 'w-full max-w-[150px]' : 'w-full max-w-[240px]'
  const frame = aspect === '1:1' ? 'aspect-square w-full' : 'aspect-video w-full'
  const confirmed = asset?.source !== 'generated' || reviewStatus === 'confirmed'

  if (asset?.thumb_url) {
    return (
      <div className={`${width} space-y-1`}>
        <button
          type="button"
          onClick={() => onPreview(asset)}
          disabled={busy}
          title={confirmed ? '已确认，点击看大图' : '待确认，点击查看并采用'}
          className={`${frame} group relative overflow-hidden rounded border transition ${
            confirmed
              ? 'border-ok/45 hover:border-ok'
              : 'border-warn/60 hover:border-warn'
          }`}
        >
          <img
            src={asset.thumb_url}
            alt={`${name} 设定图`}
            className="h-full w-full object-cover"
          />
          <span
            className={`absolute left-1.5 top-1.5 rounded px-1.5 py-0.5 text-[8px] font-medium backdrop-blur ${
              confirmed
                ? 'bg-ok/85 text-black'
                : 'bg-warn/90 text-black'
            }`}
          >
            {confirmed ? '已采用' : '待确认'}
          </span>
          {busy && (
            <span className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/70" aria-live="polite">
              <span className="h-4 w-4 animate-spin rounded-full border-2 border-accent border-t-transparent" />
              <span className="text-[9px] text-accent">{busyLabel}{typeof progress === 'number' ? ` ${progress}%` : '…'}</span>
              <span className="text-[8px] text-white/55">新图完成后需再确认</span>
            </span>
          )}
          {!busy && (
            <span className="absolute inset-x-0 bottom-0 hidden bg-black/70 py-1 text-center text-[9px] text-white group-hover:block">
              {confirmed ? '查看大图' : '查看并确认'}
            </span>
          )}
        </button>
        {!confirmed && !busy && (
          <p className="text-[9px] leading-tight text-warn">确认后才会用于分镜与视频</p>
        )}
      </div>
    )
  }

  if (busy) {
    return (
      <div
        className={`${width} ${frame} flex flex-col items-center justify-center gap-1 rounded border border-accent/40 bg-accent/5`}
        title={
          busyLabel === '写提示词'
            ? '正在按 sd-asset-engine 模板写提示词，首次约 1 分钟（同一角色再次出图会秒过）'
            : '正在出图…'
        }
        aria-live="polite"
      >
        <span className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
        <span className="text-[9px] text-accent">{busyLabel}</span>
        {typeof progress === 'number' && <span className="font-mono text-[9px] text-accent">{progress}%</span>}
      </div>
    )
  }

  if (error) {
    return (
      <div
        className={`${width} ${frame} flex flex-col items-center justify-center gap-1 rounded border border-bad/50 bg-bad/5 p-1`}
        title={error}
      >
        <span className="line-clamp-3 px-1 text-center text-[9px] leading-tight text-bad">
          {error}
        </span>
        <button
          type="button"
          onClick={onGenerate}
          className="rounded bg-bad/15 px-2 py-0.5 text-[10px] text-bad transition hover:bg-bad/25"
        >
          重试
        </button>
      </div>
    )
  }

  return (
    <button
      type="button"
      onClick={onGenerate}
      title={`为「${name}」生成${SUBJECT_LABEL[kind]}设定图`}
      className={`${width} ${frame} flex flex-col items-center justify-center gap-0.5 rounded border border-dashed border-border text-[10px] text-ink-faint transition hover:border-accent/60 hover:text-accent`}
    >
      <span className="text-[15px] leading-none">+</span>
      <span>出图</span>
    </button>
  )
}
