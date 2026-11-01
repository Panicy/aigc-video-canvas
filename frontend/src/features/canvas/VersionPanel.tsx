/** 版本记录：按时间倒序列出快照，可只读预览、恢复。 */

import { useCallback, useEffect, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { CanvasDoc, CanvasVersionRow } from './types'

export default function VersionPanel({
  canvasId,
  currentRevision,
  onRestored,
  onClose,
}: {
  canvasId: string
  currentRevision: number
  onRestored: () => void
  onClose: () => void
}) {
  const [rows, setRows] = useState<CanvasVersionRow[]>([])
  const [preview, setPreview] = useState<{ revision: number; doc: CanvasDoc } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const data = await api.get<{ items: CanvasVersionRow[] }>(`/canvases/${canvasId}/versions`)
      setRows(data.items)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '读取版本失败')
    }
  }, [canvasId])

  useEffect(() => {
    void load()
  }, [load])

  const openPreview = async (rev: number) => {
    try {
      const data = await api.get<{ revision: number; doc: CanvasDoc }>(
        `/canvases/${canvasId}/versions/${rev}`,
      )
      setPreview({ revision: data.revision, doc: data.doc })
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '读取快照失败')
    }
  }

  const restore = async (rev: number) => {
    if (!window.confirm(`恢复到 v${rev}？当前版本会先存一份快照，不会丢。`)) return
    setBusy(true)
    try {
      await api.post(`/canvases/${canvasId}/versions/${rev}/restore`)
      setPreview(null)
      onRestored()
      await load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '恢复失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <aside className="flex w-72 shrink-0 flex-col border-l border-border-soft bg-panel">
      <div className="flex items-center gap-2 border-b border-border-soft px-3 py-2">
        <span className="text-xs font-medium">版本记录</span>
        <span className="text-[10px] text-ink-faint">当前 v{currentRevision}</span>
        <button className="ml-auto text-xs text-ink-faint hover:text-ink" onClick={onClose}>
          ×
        </button>
      </div>

      {error && (
        <div className="mx-2 mt-2 rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-auto p-2">
        {rows.length === 0 && <p className="px-1 py-4 text-[10px] text-ink-faint">还没有历史版本</p>}
        <div className="space-y-1">
          {rows.map((v) => {
            const isCurrent = v.revision === currentRevision
            return (
              <div
                key={v.revision}
                className={`rounded px-2 py-1.5 ${
                  isCurrent ? 'bg-accent/10' : 'bg-white/[0.03] hover:bg-white/[0.07]'
                }`}
              >
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-[10px] text-ink">v{v.revision}</span>
                  {isCurrent && (
                    <span className="rounded bg-accent/20 px-1 text-[8px] text-accent">当前</span>
                  )}
                  <span className="ml-auto text-[9px] text-ink-faint">{v.note}</span>
                </div>
                <div className="mt-0.5 flex items-center gap-2 text-[9px] text-ink-faint">
                  <span>
                    {v.node_count} 节点 / {v.edge_count} 连线
                  </span>
                  <span className="ml-auto font-mono">
                    {new Date(v.created_at).toLocaleString('zh-CN', { hour12: false }).slice(5)}
                  </span>
                </div>
                <div className="mt-1 flex gap-1">
                  <button
                    className="rounded bg-white/[0.06] px-1.5 py-[1px] text-[9px] text-ink-dim transition-colors hover:bg-white/[0.12] hover:text-accent"
                    onClick={() => void openPreview(v.revision)}
                  >
                    预览
                  </button>
                  {!isCurrent && (
                    <button
                      className="rounded bg-white/[0.06] px-1.5 py-[1px] text-[9px] text-ink-dim transition-colors hover:bg-white/[0.12] hover:text-warn"
                      onClick={() => void restore(v.revision)}
                      disabled={busy}
                    >
                      恢复
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>

      {preview && (
        <div className="border-t border-border-soft p-2">
          <div className="mb-1 flex items-center gap-2">
            <span className="text-[10px] text-ink">v{preview.revision} 只读预览</span>
            <button className="ml-auto text-[10px] text-ink-faint" onClick={() => setPreview(null)}>
              关闭
            </button>
          </div>
          <div className="max-h-40 space-y-0.5 overflow-auto rounded bg-surface p-1.5 font-mono text-[9px] text-ink-dim">
            {preview.doc.nodes.map((n) => (
              <div key={n.id} className="truncate">
                [{n.kind}] {n.id.slice(0, 8)} · {Math.round(n.position.x)},{Math.round(n.position.y)}
              </div>
            ))}
            {preview.doc.nodes.length === 0 && <div className="text-ink-faint">（空画布）</div>}
          </div>
        </div>
      )}
    </aside>
  )
}
