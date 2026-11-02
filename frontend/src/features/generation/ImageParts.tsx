/** 分镜图相关的小组件：行内缩略图格 + 大图预览层。 */

import { useEffect } from 'react'

import type { GenerationTask } from '@/api/types'

import { generationStatusLabel, isActive } from './useGeneration'

export function ShotImageCell({
  task,
  busy,
  disabled,
  disabledHint,
  onGenerate,
  onPreview,
}: {
  task?: GenerationTask
  busy?: boolean
  disabled?: boolean
  disabledHint?: string
  onGenerate: () => void
  onPreview: (task: GenerationTask) => void
}) {
  const running = isActive(task)
  const done = task?.status === 'succeeded' && !!task.thumb_url
  const failed = task?.status === 'failed' || task?.status === 'cancelled'

  if (disabled && !done) {
    return (
      <div
        title={disabledHint ?? '先保存再出图'}
        className="flex h-[70px] w-10 items-center justify-center rounded border border-dashed border-border/60 text-[9px] text-ink-faint/60"
      >
        待存
      </div>
    )
  }

  if (done) {
    return (
      <button
        type="button"
        onClick={() => task && onPreview(task)}
        disabled={busy}
        title="点击看大图"
        className="group relative block h-[70px] w-10 overflow-hidden rounded border border-border transition hover:border-accent"
      >
        <img src={task.thumb_url!} alt="分镜图" className="h-full w-full object-cover" />
        {busy && (
          <span className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/70 text-white" aria-live="polite">
            <span className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
            <span className="text-[8px] text-accent">提交中</span>
          </span>
        )}
        {!busy && (
          <span className="absolute inset-0 hidden items-center justify-center bg-black/50 text-[9px] text-white group-hover:flex">
            查看
          </span>
        )}
      </button>
    )
  }

  if (running || busy) {
    return (
      <div
        className="flex h-[70px] w-10 flex-col items-center justify-center gap-1 rounded border border-accent/40 bg-accent/5"
        title={running ? `生成中 ${task?.progress ?? 0}%` : '提交中'}
        aria-live="polite"
      >
        <span className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
        <span className="text-[8px] text-accent">{running ? generationStatusLabel(task) : '提交中'}</span>
        {running && <span className="font-mono text-[8px] text-accent">{task?.progress ?? 0}%</span>}
      </div>
    )
  }

  return (
    <button
      type="button"
      data-testid="gen-cell"
      onClick={onGenerate}
      title={failed ? `失败：${task?.error_message ?? ''}，点击重试` : '用当前机位与动作生成分镜图'}
      className={`flex h-[70px] w-10 flex-col items-center justify-center gap-0.5 rounded border text-[9px] transition ${
        failed
          ? 'border-bad/50 bg-bad/10 text-bad hover:border-bad'
          : 'border-dashed border-border text-ink-faint hover:border-accent/60 hover:text-accent'
      }`}
    >
      <span className="text-[15px] leading-none">{failed ? '↻' : '+'}</span>
      <span>{failed ? '重试' : '出图'}</span>
    </button>
  )
}

export function ImageLightbox({
  task,
  onClose,
  onRegenerate,
  busy,
  progress,
  statusLabel,
  title = '分镜图',
  reviewStatus,
  onConfirm,
  confirming,
}: {
  task: GenerationTask
  onClose: () => void
  onRegenerate: () => void
  busy?: boolean
  progress?: number
  statusLabel?: string
  title?: string
  reviewStatus?: 'pending' | 'confirmed' | 'superseded' | null
  onConfirm?: () => void
  confirming?: boolean
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-6"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="flex max-h-full w-full max-w-4xl gap-4 overflow-hidden rounded-xl border border-border bg-canvas"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <div className="relative flex min-w-0 flex-1 items-center justify-center bg-black/40 p-3">
          {task.asset_url ? (
            <img
              src={task.asset_url}
              alt={title}
              className="max-h-[78vh] max-w-full rounded object-contain"
            />
          ) : (
            <span className="p-10 text-xs text-ink-faint">没有可显示的图片</span>
          )}
          {busy && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/70 text-white" aria-live="polite">
              <span className="h-6 w-6 animate-spin rounded-full border-2 border-accent border-t-transparent" />
              <span className="text-xs text-accent">
                {statusLabel || '生成中'}{typeof progress === 'number' ? ` ${progress}%` : '…'}
              </span>
              <span className="text-[10px] text-white/55">旧图会在新图完成后自动替换</span>
            </div>
          )}
        </div>

        <aside className="flex w-72 shrink-0 flex-col border-l border-border">
          <div className="flex items-center justify-between border-b border-border px-3 py-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-ink">{title}</span>
              {reviewStatus && (
                <span
                  className={`rounded px-1.5 py-0.5 text-[9px] ${
                    reviewStatus === 'confirmed'
                      ? 'bg-ok/15 text-ok'
                      : 'bg-warn/15 text-warn'
                  }`}
                >
                  {reviewStatus === 'confirmed' ? '已确认采用' : '待确认'}
                </span>
              )}
            </div>
            <button
              onClick={onClose}
              className="rounded px-1.5 text-ink-faint hover:bg-surface-2 hover:text-ink"
              aria-label="关闭"
            >
              ✕
            </button>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto p-3 text-[11px]">
            <div>
              <div className="mb-1 text-[10px] text-ink-faint">模型</div>
              <div className="font-mono text-ink">{task.model}</div>
            </div>
            <div>
              <div className="mb-1 text-[10px] text-ink-faint">提示词</div>
              <p className="whitespace-pre-wrap break-words leading-relaxed text-ink-dim">
                {task.prompt}
              </p>
            </div>
            <div className="flex gap-4">
              <div>
                <div className="mb-1 text-[10px] text-ink-faint">画幅</div>
                <div className="font-mono text-ink-dim">{task.params.aspect_ratio ?? '—'}</div>
              </div>
              <div>
                <div className="mb-1 text-[10px] text-ink-faint">消耗</div>
                <div className="font-mono text-ink-dim">{task.points_settled || task.points_estimated} 点</div>
              </div>
            </div>
            <div>
              <div className="mb-1 text-[10px] text-ink-faint">生成时间</div>
              <div className="font-mono text-ink-dim">
                {new Date(task.finished_at ?? task.created_at).toLocaleString('zh-CN')}
              </div>
            </div>
          </div>

          <div className="border-t border-border p-3">
            {onConfirm && reviewStatus !== 'confirmed' && (
              <button
                onClick={onConfirm}
                disabled={busy || confirming}
                className="btn-primary mb-2 w-full text-xs disabled:opacity-50"
              >
                {confirming ? '确认中…' : '确认采用'}
              </button>
            )}
            <button
              onClick={onRegenerate}
              disabled={busy}
              className={`${onConfirm ? 'btn-secondary' : 'btn-primary'} w-full text-xs disabled:opacity-50`}
            >
              {busy ? `${statusLabel || '生成中'}${typeof progress === 'number' ? ` ${progress}%` : '…'}` : '重新生成'}
            </button>
            <p className="mt-2 text-[10px] leading-relaxed text-ink-faint">
              {onConfirm
                ? '确认后才会作为分镜、画布和 H3 的正式参考。重新生成会再扣一次积分。'
                : '重新生成会再扣一次积分，旧图仍留在资产库。'}
            </p>
          </div>
        </aside>
      </div>
    </div>
  )
}
