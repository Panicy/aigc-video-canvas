/**
 * 画布节点尺寸与画幅预设 —— 前后端的**同一套口径**。
 *
 * 后端 `canvas_service.py` 的 `NODE_W / CARD_CHROME_H / card_height()` 必须与这里
 * 保持一致：自动排布用后端算的卡片高度推下一行，前端渲染若比它高，行与行就压在一起。
 *
 * 三类媒体节点都按「卡片宽度固定 + 媒体区跟随画幅」渲染：
 * 宽固定 → 列能对齐；画幅决定高度 → 画面不裁切。
 */

export type NodeKind = 'text' | 'image' | 'video' | 'asset' | 'compose' | 'agent'

/** 卡片宽度。普通媒体卡统一 320，只有参考图/素材/导演台/Agent 是窄卡 */
export const NODE_WIDTH: Record<NodeKind, number> = {
  text: 320,
  image: 320,
  video: 300,
  asset: 220,
  compose: 240,
  agent: 260,
}

/** 设定参考图（角色/场景/道具）用窄卡：它们是"看个样子"的素材，不该占主视觉 */
export const REF_WIDTH = 220

/** 图片节点宽度：带 subject_kind 的是设定参考图，窄一档 */
export function imageWidth(data?: Record<string, unknown>): number {
  return data?.subject_kind ? REF_WIDTH : NODE_WIDTH.image
}

/** 卡片上下装饰：标题行 20 + p-2.5 上下 20 + 媒体 mb-2 8 = 48 */
export const CARD_CHROME_H = 48
/** p-2.5 左右，媒体区可用宽 = 卡片宽 - 20 */
export const CARD_PAD_X = 20
/** 媒体区最高值，防止脏数据（如 1:99）把一张卡拉成无限高 */
export const MEDIA_MAX_H = 560

/** 设定图的画幅预设：角色立绘竖版、场景横版、道具方图 */
export const SUBJECT_ASPECT: Record<string, string> = {
  character: '16:9',
  scene: '16:9',
  prop: '1:1',
  shot: '9:16',
}

/** 各节点类型的默认画幅 */
export const DEFAULT_ASPECT = {
  image: '9:16',
  video: '9:16',
  compose: '16:9',
} as const

/** 画幅档位（与后端 catalog 的 image aspects 对齐，常用的排在前面） */
export const IMAGE_ASPECTS = ['3:4', '1:1', '16:9', '9:16', '4:3', '3:2', '2:3', '21:9']

export function parseRatio(r: string | undefined): [number, number] {
  if (!r || r === 'adaptive') return [16, 9]
  const [w, h] = String(r).split(':').map(Number)
  return w > 0 && h > 0 ? [w, h] : [16, 9]
}

/** 媒体区实际像素尺寸：先按内宽算高，超过 maxH 就等比收窄（不裁画面） */
export function mediaBox(
  cardWidth: number,
  ratio: string | undefined,
  maxH = MEDIA_MAX_H,
): { width: number; height: number } {
  const [a, b] = parseRatio(ratio)
  const innerW = cardWidth - CARD_PAD_X
  const h = (innerW * b) / a
  if (h <= maxH) return { width: innerW, height: Math.round(h) }
  return { width: Math.round((maxH * a) / b), height: maxH }
}

/** 一张卡的预估高度（与后端 card_height 同公式） */
export function cardHeight(kind: NodeKind, data?: Record<string, unknown>): number {
  const w = kind === 'image' ? imageWidth(data) : (NODE_WIDTH[kind] ?? 300)
  if (kind === 'image') {
    const ratio =
      String(data?.aspect_ratio ?? '') || SUBJECT_ASPECT[String(data?.subject_kind ?? '')] || DEFAULT_ASPECT.image
    return CARD_CHROME_H + mediaBox(w, ratio).height
  }
  if (kind === 'video') {
    return CARD_CHROME_H + mediaBox(w, String(data?.ratio ?? DEFAULT_ASPECT.video)).height
  }
  if (kind === 'compose') return CARD_CHROME_H + mediaBox(w, DEFAULT_ASPECT.compose).height
  if (kind === 'text') return 300
  return 260
}

/** 主体（角色/场景/道具）建图时的默认画幅 */
export function subjectAspect(kind: string | undefined): string {
  return SUBJECT_ASPECT[String(kind ?? '')] || DEFAULT_ASPECT.image
}
