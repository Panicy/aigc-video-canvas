/** 画布文档状态：加载、自动保存（debounce + 乐观锁）、节点增删改。 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  applyEdgeChanges,
  applyNodeChanges,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
  type Viewport,
} from '@xyflow/react'

import { ApiError, api } from '@/api/client'
import type { CanvasDetail, CanvasDoc, CanvasNode, DataType } from './types'

export type RFNode = Node<Record<string, unknown>>
export type RFEdge = Edge

const AUTOSAVE_MS = 2500

function toRF(doc: CanvasDoc): { nodes: RFNode[]; edges: RFEdge[]; viewport: Viewport } {
  const nodes: RFNode[] = doc.nodes.map((n) => ({
    id: n.id,
    type: n.kind,
    position: n.position,
    data: { ...n.data, kind: n.kind, estimate: n.estimate },
    ...(n.width ? { width: n.width } : {}),
    ...(n.height ? { style: { height: n.height } } : {}),
  }))
  const edges: RFEdge[] = doc.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    sourceHandle: e.sourceHandle,
    targetHandle: e.targetHandle,
    data: e.data ?? {},
    type: 'smoothstep',
    animated: (e.data?.source_type ?? '') === 'VIDEO',
  }))
  return { nodes, edges, viewport: doc.viewport }
}

function fromRF(
  nodes: RFNode[],
  edges: RFEdge[],
  viewport: Viewport,
): CanvasDoc {
  return {
    schema_version: 1,
    nodes: nodes.map<CanvasNode>((n) => {
      const { estimate: _e, kind: _k, ...rest } = n.data as Record<string, unknown>
      return {
        id: n.id,
        kind: (n.type ?? 'unknown') as CanvasNode['kind'],
        position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
        data: rest,
      }
    }),
    edges: edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      sourceHandle: e.sourceHandle ?? 'out',
      targetHandle: e.targetHandle ?? 'in',
      data: (e.data ?? {}) as { source_type?: DataType; issues?: string[] },
    })),
    viewport: { x: Math.round(viewport.x), y: Math.round(viewport.y), zoom: +viewport.zoom.toFixed(3) },
  }
}

export type SaveState = 'idle' | 'dirty' | 'saving' | 'saved' | 'conflict' | 'error'

export function useCanvasDoc(canvasId: string) {
  const [detail, setDetail] = useState<CanvasDetail | null>(null)
  const [nodes, setNodes] = useState<RFNode[]>([])
  const [edges, setEdges] = useState<RFEdge[]>([])
  const [viewport, setViewport] = useState<Viewport>({ x: 0, y: 0, zoom: 1 })
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState<{ latestRevision: number } | null>(null)

  const revisionRef = useRef(1)
  const conflictRef = useRef<{ latestRevision: number } | null>(null)
  const loadedRef = useRef(false)
  // 已保存内容指纹：判断"有没有真改动"要看内容，不能靠事件计数 ——
  // 否则保存后刷新 estimate 这类内部更新会立刻把状态打回"未保存"
  const savedDigestRef = useRef('')
  const dirtyRef = useRef(false)
  const viewportRef = useRef(viewport)
  viewportRef.current = viewport

  const load = useCallback(
    async (canvas?: string) => {
      const id = canvas ?? canvasId
      if (!id) return
      setError(null)
      loadedRef.current = false
      try {
        const data = await api.get<CanvasDetail>(`/canvases/${id}`)
        const rf = toRF(data.doc)
        setDetail(data)
        setNodes(rf.nodes)
        setEdges(rf.edges)
        setViewport(rf.viewport)
        revisionRef.current = data.head_revision
        savedDigestRef.current = JSON.stringify(rf)
        setSaveState('idle')
        setConflict(null)
        conflictRef.current = null
        // 让变更监听在下一帧才生效，避免加载即触发保存
        window.setTimeout(() => {
          loadedRef.current = true
        }, 0)
      } catch (e) {
        setError(e instanceof ApiError ? e.message : '加载画布失败')
      }
    },
    [canvasId],
  )

  useEffect(() => {
    void load()
  }, [load])

  const serialize = useCallback(
    () => fromRF(nodes, edges, viewportRef.current),
    [nodes, edges],
  )

  const save = useCallback(
    async (opts: { force?: boolean; note?: string } = {}): Promise<boolean> => {
      if (!detail) return false
      setSaveState('saving')
      try {
        // 冲突后点「强制覆盖」时，用服务器当前版本号作为 base —— 这样服务端认得出
        // 我是"知道你在哪一版"的基础上覆盖，而不是乱写
        const base =
          opts.force && conflictRef.current
            ? conflictRef.current.latestRevision
            : revisionRef.current
        const data = await api.put<CanvasDetail>(`/canvases/${detail.id}`, {
          doc: serialize(),
          base_revision: base,
          note: opts.note ?? 'auto',
        })
        revisionRef.current = data.head_revision
        savedDigestRef.current = JSON.stringify(fromRF(nodes, edges, viewportRef.current))
        setDetail((prev) => (prev ? { ...prev, ...data } : data))
        setSaveState('saved')
        setConflict(null)
        setError(null)
        if (data.doc) {
          const rf = toRF(data.doc)
          setNodes((prev) =>
            prev.map((n) => {
              const fresh = rf.nodes.find((x) => x.id === n.id)
              return fresh ? { ...n, data: { ...n.data, estimate: fresh.data.estimate } } : n
            }),
          )
        }
        return true
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          const d = e.detail as { current_revision?: number } | undefined
          const latest = d?.current_revision ?? 0
          conflictRef.current = { latestRevision: latest }
          setConflict({ latestRevision: latest })
          setSaveState('conflict')
          setError('画布已被别处修改。可以「拉最新」看别人的版本，或「强制覆盖」用你的。')
        } else {
          setSaveState('error')
          setError(e instanceof ApiError ? e.message : '保存失败')
        }
        return false
      }
    },
    [detail, serialize, nodes, edges],
  )

  // 自动保存：先比对内容指纹，真变了才存
  useEffect(() => {
    if (!loadedRef.current) return
    const digest = JSON.stringify(fromRF(nodes, edges, viewportRef.current))
    if (digest === savedDigestRef.current) return
    dirtyRef.current = true
    setSaveState((s) => (s === 'saving' ? s : 'dirty'))
    const timer = window.setTimeout(() => {
      if (dirtyRef.current) {
        dirtyRef.current = false
        void save({ note: 'auto' })
      }
    }, AUTOSAVE_MS)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges, viewport])

  const onNodesChange = useCallback((changes: NodeChange<RFNode>[]) => {
    setNodes((nds) => applyNodeChanges(changes, nds))
  }, [])

  const onEdgesChange = useCallback((changes: EdgeChange<RFEdge>[]) => {
    setEdges((eds) => applyEdgeChanges(changes, eds))
  }, [])

  const updateNodeData = useCallback((id: string, patch: Record<string, unknown>) => {
    setNodes((nds) =>
      nds.map((n) => (n.id === id ? { ...n, data: { ...n.data, ...patch } } : n)),
    )
  }, [])

  const addNode = useCallback((node: RFNode) => {
    setNodes((nds) => [...nds, node])
  }, [])

  const removeNode = useCallback((id: string) => {
    setNodes((nds) => nds.filter((n) => n.id !== id))
    setEdges((eds) => eds.filter((e) => e.source !== id && e.target !== id))
  }, [])

  /** 只删连线（连线悬停 1 秒后出现的小剪刀） */
  const removeEdge = useCallback((id: string) => {
    setEdges((eds) => eds.filter((e) => e.id !== id))
  }, [])

  const connect = useCallback((edge: RFEdge) => {
    setEdges((eds) => {
      if (eds.some((e) => e.source === edge.source && e.target === edge.target)) return eds
      return [...eds, edge]
    })
  }, [])

  /** 某节点上游的所有节点（用于 @引用 与首帧自动取图） */
  const incoming = useCallback(
    (nodeId: string) => {
      const srcIds = edges.filter((e) => e.target === nodeId).map((e) => e.source)
      return nodes.filter((n) => srcIds.includes(n.id))
    },
    [nodes, edges],
  )

  const priceOf = useCallback(
    (node: { type?: string; data: Record<string, unknown> }): number => {
      const est = (node.data as { estimate?: { points?: number } }).estimate
      if (est?.points) return est.points
      // 后端估价还没回来时前端兜底算一遍（同一套价格表）
      const prices = detail?.prices ?? {}
      if (node.type === 'video') {
        const res = String(node.data.resolution ?? '768P')
        const dur = Number(node.data.duration ?? 5)
        return (prices[`video:${res}`] ?? 0) * dur
      }
      if (node.type === 'image') {
        const model = String(node.data.model ?? 'gpt-image-2')
        const tier = model.endsWith('4K') ? '4K' : model.endsWith('2K') ? '2K' : '1K'
        return prices[`image:${model}:${tier}`] ?? 0
      }
      return 0
    },
    [detail],
  )

  return useMemo(
    () => ({
      detail,
      nodes,
      edges,
      viewport,
      saveState,
      error,
      conflict,
      setViewport,
      setError,
      setConflict,
      reload: load,
      save,
      onNodesChange,
      onEdgesChange,
      updateNodeData,
      addNode,
      removeNode,
      removeEdge,
      connect,
      incoming,
      priceOf,
      serialize,
    }),
    [
      detail,
      nodes,
      edges,
      viewport,
      saveState,
      error,
      conflict,
      load,
      save,
      onNodesChange,
      onEdgesChange,
      updateNodeData,
      addNode,
      removeNode,
      removeEdge,
      connect,
      incoming,
      priceOf,
      serialize,
    ],
  )
}
