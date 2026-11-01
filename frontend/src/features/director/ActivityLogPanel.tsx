/**
 * 运行日志面板：展示智能体（大脑 LLM）与生图模型的调用过程。
 *
 * 后端合并持久化事件、已有任务/智能体历史与当前实时事件，前端轮询展示。
 * 颜色：pending 蓝 / ok 绿 / fail 红 / info 灰。
 * 分类图标：LLM 用 "智"、image 用 "图"、video 用 "影"。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { ActivityLogEntry } from '@/api/types'

const CATEGORY_ICON: Record<string, string> = {
  llm: '智',
  script: '剧',
  storyboard: '镜',
  image: '图',
  video: '影',
}
const CATEGORY_LABEL: Record<string, string> = {
  llm: '大脑LLM',
  script: '剧本',
  storyboard: '分镜',
  image: '生图',
  video: '视频',
}

const STATUS_STYLE: Record<string, string> = {
  pending: 'border-accent/50 bg-accent/10 text-accent',
  ok: 'border-ok/50 bg-ok/10 text-ok',
  fail: 'border-bad/50 bg-bad/10 text-bad',
  info: 'border-border bg-white/[0.04] text-ink-dim',
}

const STATUS_LABEL: Record<string, string> = {
  pending: '进行中',
  ok: '完成',
  fail: '失败',
  info: '记录',
}

const META_LABEL: Record<string, string> = {
  model: '模型',
  stream: '流式输出',
  duration_s: '耗时（秒）',
  timeout_s: '超时限制（秒）',
  round: '当前轮次',
  rounds: '总轮次',
  message_count: '上下文消息数',
  history_messages: '历史消息数',
  input_chars: '输入字符数',
  output_chars: '输出字符数',
  request_chars: '用户指令字符数',
  response_chars: '回复字符数',
  request_preview: '用户指令',
  response_preview: '回复摘要',
  available_tools: '可用工具数',
  tool_calls: '工具调用数',
  tool_calls_so_far: '已调用工具数',
  tool_count: '本轮工具数',
  tool_name: '工具',
  tool_call_id: '工具调用 ID',
  tools: '工具计划',
  arguments: '工具参数',
  result_preview: '执行结果',
  finish_reason: '结束原因',
  temperature: '随机度',
  max_tokens: '最大输出 Token',
  usage: 'Token 用量',
  tokens: 'Token 总量',
  skills: '已装配技能',
  loaded_files: '读取文件',
  context: '上下文预算',
  session_id: '会话 ID',
  task_id: '任务 ID',
  target_kind: '目标类型',
  target_id: '目标 ID',
  error_code: '错误码',
  hint: '处理建议',
  run_id: '调用 ID',
  event_kind: '事件阶段',
  started_at: '开始时间',
  finished_at: '结束时间',
  episode_no: '集号',
  scene_no: '场号',
  scene_id: '场次 ID',
  queue_index: '当前队列位置',
  queue_total: '队列总数',
  mode: '执行模式',
  skill: '执行技能',
  skill_version: '技能版本',
  target_duration_s: '目标时长（秒）',
  scenes: '场次数',
  beats: '节拍数',
  segments: '生成段数',
  shots: '真实镜头数',
  material_mode: '素材模式',
  storyboard_route: '拆镜路由',
  duration_plan: 'H3 分段时长',
  repairs: '时长校正明细',
  attempt: '门禁版本',
  error: '失败字段',
  next_action: '下一步',
  coverage_ready: '节拍覆盖通过',
  agent_report_error: '智能体异常',
  chars: '提示词字符数',
  quality: '正文验收',
  quality_warning: '质量提示',
  phase: '处理阶段',
}

function metaValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function collapseActivityRuns(entries: ActivityLogEntry[]): ActivityLogEntry[] {
  const result: ActivityLogEntry[] = []
  const runPositions = new Map<string, number>()

  for (const entry of entries) {
    const runId = typeof entry.meta?.run_id === 'string' ? entry.meta.run_id : ''
    const isLegacyStart =
      !runId && entry.action === 'llm' && entry.status === 'pending' && /^开始(?:（流式）)?\s*·\s*model=/.test(entry.detail)
    if (isLegacyStart) continue
    if (!runId) {
      result.push(entry)
      continue
    }

    const position = runPositions.get(runId)
    if (position === undefined) {
      runPositions.set(runId, result.length)
      result.push({
        ...entry,
        id: `run:${runId}`,
        meta: { ...entry.meta, started_at: entry.ts },
      })
      continue
    }

    const started = result[position]
    result[position] = {
      ...entry,
      id: `run:${runId}`,
      meta: {
        ...started.meta,
        ...entry.meta,
        started_at: started.meta?.started_at ?? started.ts,
        finished_at: entry.ts,
      },
    }
  }

  return result
}

function ActivityEntryCard({
  entry,
  entryKey,
  expanded,
  onToggle,
}: {
  entry: ActivityLogEntry
  entryKey: string
  expanded: boolean
  onToggle: (key: string) => void
}) {
  const metaEntries = Object.entries(entry.meta ?? {}).filter(([, value]) => value !== null && value !== undefined && value !== '')
  const meta = entry.meta ?? {}
  const usage = typeof meta.usage === 'object' && meta.usage ? (meta.usage as Record<string, unknown>) : {}
  const legacyTimeout = entry.detail.match(/超时[（(]([\d.]+)s[）)]/)?.[1]
  const statusLabel =
    entry.status === 'pending' && /开始|已提交|排队/.test(`${entry.action} ${entry.detail}`)
      ? '开始'
      : STATUS_LABEL[entry.status] ?? entry.status
  const displayAction =
    entry.action === 'llm'
      ? entry.status === 'fail'
        ? '模型调用失败'
        : entry.status === 'ok'
          ? '模型调用完成'
          : '模型调用'
      : entry.action
  const failureHint =
    entry.status === 'fail'
      ? meta.hint
        ? metaValue(meta.hint)
        : meta.error_code === 'llm_timeout' || legacyTimeout
          ? '请求超过模型等待时间。可减少单次生成内容、拆分集数，或切换响应更快的模型后重试。'
          : ''
      : ''
  const quickFacts = [
    meta.model ? `模型 ${metaValue(meta.model)}` : '',
    meta.skill ? `技能 ${metaValue(meta.skill)}` : '',
    meta.episode_no ? `第 ${metaValue(meta.episode_no)} 集` : '',
    meta.scene_no ? `第 ${metaValue(meta.scene_no)} 场` : '',
    meta.queue_index && meta.queue_total
      ? `队列 ${metaValue(meta.queue_index)}/${metaValue(meta.queue_total)}`
      : '',
    meta.round ? `第 ${metaValue(meta.round)} 轮` : '',
    meta.duration_s !== undefined ? `${metaValue(meta.duration_s)}s` : '',
    meta.timeout_s !== undefined || legacyTimeout ? `超时上限 ${metaValue(meta.timeout_s ?? legacyTimeout)}s` : '',
    meta.input_chars !== undefined ? `输入 ${metaValue(meta.input_chars)} 字` : '',
    meta.output_chars !== undefined ? `输出 ${metaValue(meta.output_chars)} 字` : '',
    usage.total_tokens || meta.tokens ? `${metaValue(usage.total_tokens ?? meta.tokens)} tokens` : '',
    meta.tool_name ? `工具 ${metaValue(meta.tool_name)}` : '',
  ].filter(Boolean)

  return (
    <div className={`rounded-lg border px-2.5 py-2 ${STATUS_STYLE[entry.status] ?? STATUS_STYLE.info}`}>
      <div className="flex items-start gap-2">
        <span className="mt-0.5 w-5 shrink-0 text-center font-mono text-[10px] font-bold">
          {CATEGORY_ICON[entry.category] ?? '·'}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-[11px]">
            <span className="min-w-0 flex-1 font-medium">{displayAction}</span>
            <span className="shrink-0 rounded-full bg-black/15 px-1.5 py-0.5 text-[9px] opacity-80">
              {statusLabel}
            </span>
            <span className="shrink-0 font-mono text-[10px] text-ink-faint">{fmtTime(entry.ts)}</span>
          </div>
          <p className="mt-0.5 whitespace-pre-wrap break-words text-[11.5px] leading-relaxed text-ink-dim">
            {entry.detail}
          </p>
          {quickFacts.length > 0 && (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {quickFacts.map((fact) => (
                <span key={fact} className="rounded bg-black/15 px-1.5 py-0.5 font-mono text-[9px] text-ink-faint">
                  {fact}
                </span>
              ))}
            </div>
          )}
          {failureHint && (
            <div className="mt-2 rounded-md border border-current/15 bg-black/15 px-2 py-1.5 text-[10px] leading-relaxed text-ink-dim">
              <span className="font-medium text-current">处理建议：</span>{failureHint}
            </div>
          )}
          {metaEntries.length > 0 && (
            <button
              className="mt-1.5 text-[10px] text-ink-faint transition-colors hover:text-ink"
              onClick={() => onToggle(entryKey)}
            >
              {expanded ? '收起详情' : `查看详情 · ${metaEntries.length} 项`} {expanded ? '⌃' : '⌄'}
            </button>
          )}
        </div>
      </div>

      {expanded && metaEntries.length > 0 && (
        <div className="anim-fade mt-2 space-y-2 border-t border-white/[0.08] pt-2">
          {metaEntries.map(([key, value]) => (
            <div key={key} className="grid grid-cols-[88px_minmax(0,1fr)] gap-2 text-[10px] leading-relaxed">
              <span className="text-ink-faint">{META_LABEL[key] ?? key}</span>
              <pre className="min-w-0 whitespace-pre-wrap break-all font-sans text-ink-dim">{metaValue(value)}</pre>
            </div>
          ))}
          {entry.source && (
            <div className="grid grid-cols-[88px_minmax(0,1fr)] gap-2 text-[10px]">
              <span className="text-ink-faint">记录来源</span>
              <span className="text-ink-dim">{entry.source}</span>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function fmtTime(ts: string): string {
  try {
    const d = new Date(ts)
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(
      d.getSeconds(),
    ).padStart(2, '0')}`
  } catch {
    return ts
  }
}

export function ActivityLogPanel({
  projectId,
  open,
  onClose,
  variant = 'modal',
}: {
  projectId: string
  open: boolean
  onClose: () => void
  variant?: 'modal' | 'dock'
}) {
  const [entries, setEntries] = useState<ActivityLogEntry[]>([])
  const [category, setCategory] = useState<'all' | 'llm' | 'script' | 'storyboard' | 'image' | 'video'>('all')
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [loading, setLoading] = useState(false)
  const [fetchError, setFetchError] = useState<string | null>(null)
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [expandedEntries, setExpandedEntries] = useState<Set<string>>(() => new Set())
  const timerRef = useRef<number | null>(null)

  const toggleEntry = (key: string) => {
    setExpandedEntries((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const refresh = useCallback(async (showLoading = false) => {
    if (showLoading) setLoading(true)
    try {
      const d = await api.get<{ items: ActivityLogEntry[] }>(
        `/projects/${projectId}/activity-log?limit=120`,
      )
      setEntries(d.items)
      setFetchError(null)
      setLastUpdated(new Date())
    } catch (error) {
      setFetchError(error instanceof ApiError ? error.message : '运行日志加载失败，请稍后重试')
    } finally {
      if (showLoading) setLoading(false)
    }
  }, [projectId])

  useEffect(() => {
    if (!open) return
    void refresh(true)
  }, [open, refresh])

  useEffect(() => {
    if (!open || !autoRefresh) return
    timerRef.current = window.setInterval(() => void refresh(), 3000)
    return () => {
      if (timerRef.current) window.clearInterval(timerRef.current)
    }
  }, [open, autoRefresh, refresh])

  if (!open) return null

  const displayEntries = collapseActivityRuns(entries)
  const visibleEntries = displayEntries.filter((entry) => category === 'all' || entry.category === category)
  const counts = displayEntries.reduce<Record<string, number>>((result, entry) => {
    result[entry.category] = (result[entry.category] ?? 0) + 1
    return result
  }, {})

  const panel = (
    <>
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[14px] font-semibold">运行日志</h3>
          <span className="text-[11px] text-ink-faint">
            {variant === 'dock' ? '历史 + 实时' : '数据库历史 + 当前实时过程'}
          </span>
          {lastUpdated && (
            <span className="text-[10px] text-ink-faint">更新于 {fmtTime(lastUpdated.toISOString())}</span>
          )}
          <button className="btn-ghost ml-auto" onClick={() => void refresh(true)} disabled={loading}>
            {loading ? '读取中…' : '刷新'}
          </button>
          <button className="btn-ghost" onClick={onClose}>
            关闭
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setCategory('all')}
            className={`rounded-full px-2 py-1 text-[11px] ${category === 'all' ? 'bg-accent/15 text-accent' : 'bg-white/[0.06] text-ink-dim'}`}
          >
            全部 {displayEntries.length}
          </button>
          {(['llm', 'script', 'storyboard', 'image', 'video'] as const).map((c) => (
            <button
              key={c}
              onClick={() => setCategory(c)}
              className={`rounded-full px-2 py-1 text-[11px] hover:text-accent ${category === c ? 'bg-accent/15 text-accent' : 'bg-white/[0.06] text-ink-dim'}`}
            >
              {CATEGORY_ICON[c]} {CATEGORY_LABEL[c]} {counts[c] ?? 0}
            </button>
          ))}
          <label className="ml-auto flex items-center gap-1 text-[11px] text-ink-faint">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            自动刷新
          </label>
        </div>

        {fetchError && (
          <div className="flex items-center gap-2 rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-[11px] text-bad">
            <span className="min-w-0 flex-1">读取失败：{fetchError}</span>
            <button className="shrink-0 underline" onClick={() => void refresh(true)}>
              重试
            </button>
          </div>
        )}

        <div className="flex-1 space-y-1.5 overflow-y-auto pr-1">
          {loading && entries.length === 0 && (
            <p className="py-6 text-center text-[12px] text-ink-faint">正在读取运行记录…</p>
          )}
          {!loading && !fetchError && visibleEntries.length === 0 && (
            <p className="py-6 text-center text-[12px] text-ink-faint">
              {entries.length === 0
                ? '还没有运行记录。智能体、正文、出图或视频任务开始后会实时显示。'
                : `当前没有${CATEGORY_LABEL[category] ?? ''}记录。`}
            </p>
          )}
          {[...visibleEntries].reverse().map((entry, index) => {
            const entryKey = entry.id ?? `${entry.ts}-${entry.category}-${entry.action}-${index}`
            return (
              <ActivityEntryCard
                key={entryKey}
                entry={entry}
                entryKey={entryKey}
                expanded={expandedEntries.has(entryKey)}
                onToggle={toggleEntry}
              />
            )
          })}
        </div>
    </>
  )

  if (variant === 'dock') {
    return (
      <aside className="anim-log-dock-in z-40 flex h-full w-[clamp(320px,27vw,420px)] shrink-0 flex-col gap-3 overflow-hidden border-l border-white/[0.07] bg-[#111719] p-3 shadow-[-12px_0_36px_rgba(0,0,0,0.28)] max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:w-[min(400px,92vw)] max-lg:shadow-[-20px_0_60px_rgba(0,0,0,0.6)]">
        {panel}
      </aside>
    )
  }

  return (
    <div
      className="fixed inset-0 z-[120] flex items-center justify-center bg-black/75 p-3 backdrop-blur-sm sm:p-6"
      onClick={onClose}
    >
      <div
        className="card flex max-h-[min(82vh,760px)] w-full max-w-3xl flex-col gap-3 p-4 shadow-2xl sm:p-5"
        onClick={(e) => e.stopPropagation()}
      >
        {panel}
      </div>
    </div>
  )
}
