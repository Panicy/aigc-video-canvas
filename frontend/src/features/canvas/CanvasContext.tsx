/** 画布上下文：节点组件从这里拿「改自己、查上游、触发生成」的能力。 */

import { createContext, useContext } from 'react'

import type { CameraPreset, CanvasMeta } from './types'

export type CanvasCtx = {
  canvasId: string
  projectId: string
  meta: CanvasMeta | null
  prices: Record<string, number>
  updateNode: (id: string, patch: Record<string, unknown>) => void
  removeNode: (id: string) => void
  duplicateNode: (id: string) => void
  /** 上游已连线的节点（@引用 与首帧取图用） */
  incoming: (id: string) => { id: string; type?: string; data: Record<string, unknown> }[]
  /** 把生成的资产落成一个新的 asset 节点并连线到 source */
  spawnAssetNode: (
    sourceNodeId: string,
    asset: { id: string; name: string; url?: string; thumb_url?: string; kind: string },
  ) => void
  priceOf: (node: { type?: string; data: Record<string, unknown> }) => number
  /** 是否处于多选（框选 ≥2 个节点）：此时所有节点的参数弹窗都应该收起 */
  multiSelected: boolean
  presets: CameraPreset[]
  /** 提交生成任务；内部做轮询与回写 */
  runImage: (nodeId: string) => Promise<void>
  runVideo: (nodeId: string) => Promise<void>
  refreshNode: (nodeId: string) => Promise<void>
  toast: (msg: string, tone?: 'ok' | 'warn' | 'bad') => void
}

export const CanvasContext = createContext<CanvasCtx | null>(null)

export function useCanvas(): CanvasCtx {
  const ctx = useContext(CanvasContext)
  if (!ctx) throw new Error('CanvasContext 未提供')
  return ctx
}
